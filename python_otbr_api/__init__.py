"""API to interact with the Open Thread Border Router REST API."""

from __future__ import annotations

from enum import Enum, auto
from http import HTTPStatus
from typing import Any
import json
import logging
import re
import warnings

import aiohttp
import voluptuous as vol  # type: ignore[import]

from .models import (
    ActiveDataSet,
    EphemeralKeyActivationResult,
    EphemeralKeyState,
    EphemeralKeyStatus,
    PendingDataSet,
    Timestamp,
)

# 5 minutes as recommended by
# https://github.com/openthread/openthread/discussions/8567#discussioncomment-4468920
PENDING_DATASET_DELAY_TIMER = 5 * 60 * 1000

# How long a pending dataset write may take. A border router that registers
# the dataset with the Thread leader (ot-br-posix#3582) waits up to 30 s for
# the leader's verdict before it answers; a client that gives up sooner can
# never receive that verdict. A longer client timeout is honoured as it is.
PENDING_DATASET_TIMEOUT = 40

# From this REST API version the router registers pending datasets with the
# Thread leader (ot-br-posix#3582).
_LEADER_REGISTRATION_API_VERSION = (0, 6, 0)
# A semantic version; the patch number may be missing.
_API_VERSION = re.compile(
    r"(\d+)\.(\d+)(?:\.(\d+))?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
)

_LOGGER = logging.getLogger(__name__)

# OTBR flipped the REST API from PascalCase to camelCase in ot-br-posix
# PR #2514 (Sept 2025). The models speak camelCase internally; this table
# translates both directions at the HTTP boundary for legacy servers.
_CAMEL_TO_PASCAL: dict[str, str] = {
    # Timestamp
    "authoritative": "Authoritative",
    "seconds": "Seconds",
    "ticks": "Ticks",
    # SecurityPolicy
    "autonomousEnrollment": "AutonomousEnrollment",
    "commercialCommissioning": "CommercialCommissioning",
    "externalCommissioning": "ExternalCommissioning",
    "nativeCommissioning": "NativeCommissioning",
    "networkKeyProvisioning": "NetworkKeyProvisioning",
    "nonCcmRouters": "NonCcmRouters",
    "obtainNetworkKey": "ObtainNetworkKey",
    "rotationTime": "RotationTime",
    "routers": "Routers",
    "tobleLink": "TobleLink",
    # ActiveDataSet
    "activeTimestamp": "ActiveTimestamp",
    "channelMask": "ChannelMask",
    "channel": "Channel",
    "extPanId": "ExtPanId",
    "meshLocalPrefix": "MeshLocalPrefix",
    "networkKey": "NetworkKey",
    "networkName": "NetworkName",
    "panId": "PanId",
    "pskc": "PSKc",
    "securityPolicy": "SecurityPolicy",
    # PendingDataSet
    "activeDataset": "ActiveDataset",
    "delay": "Delay",
    "pendingTimestamp": "PendingTimestamp",
}
_PASCAL_TO_CAMEL: dict[str, str] = {v: k for k, v in _CAMEL_TO_PASCAL.items()}


class KeyFormat(Enum):
    """JSON key format used by the OTBR REST API.

    PASCAL_CASE is the pre-Sept-2025 wire format (ot-br-posix pre-#2514):
    writes are rewritten to PascalCase. CAMEL_CASE covers every post-flip
    server, including the Sept-2025..April-2026 window where some keys
    (e.g. `Routers` in SecurityPolicy) still came back PascalCase — reads
    always run through the PascalCase normalization table so those
    stragglers are picked up transparently.
    """

    CAMEL_CASE = "camel"
    PASCAL_CASE = "pascal"


class _UndefinedType(Enum):
    """Singleton sentinel distinguishing "not probed yet" from a probed None."""

    UNDEFINED = auto()


_UNDEFINED = _UndefinedType.UNDEFINED


class OTBRError(Exception):
    """Raised on error."""


class FactoryResetNotSupportedError(OTBRError):
    """Raised when attempting to factory reset a router which does not support it."""


class GetBorderAgentIdNotSupportedError(OTBRError):
    """Raised when attempting to get the agent ID if the router does not support it."""


class ThreadNetworkActiveError(OTBRError):
    """Raised on attempts to modify the active dataset when thread network is active."""


class EphemeralKeyNotSupportedError(OTBRError):
    """Raised when the router does not support the ephemeral key (ePSKc) feature."""


class EphemeralKeyConflictError(OTBRError):
    """Raised when activating an ephemeral key while the feature is disabled or a
    key is already active."""


class PendingDatasetConflictError(OTBRError):
    """Raised when a pending dataset write is refused because one is in place.

    Its own type rather than a plain OTBRError: the caller's next step is
    different from the one a transport or protocol failure calls for, since
    nothing was written and the state that made the write wrong is readable.
    """


class PendingDatasetRejectedError(OTBRError):
    """Raised when the border router rejected a pending dataset.

    A border router that registers a pending dataset with the Thread leader
    (https://github.com/openthread/ot-br-posix/pull/3582) answers 409 when
    nothing new was registered. The reason it gives, if any, is in `reason`:

    - "rejected by leader": the leader refused the dataset, for instance
      because its pending or active timestamp does not advance. The caller
      has to change what it asked for.
    - no reason (`reason` is empty): the router is not attached to a
      network, or an earlier registration -- a previous write, or the
      router's own -- is still being answered; the router does not say
      which. That keeps it busy until the exchange with the leader
      finalizes, which can take up to about 90 seconds, well past the
      router's 30 second wait. An earlier write may yet take effect: retry
      the same dataset later, rather than change it.

    A 409 for an exchange that was aborted after the dataset went out is not
    a rejection; it is raised as PendingDatasetOutcomeUnknownError.
    """

    def __init__(self, reason: str) -> None:
        """Initialize with the reason the border router gave, if any."""
        super().__init__(
            f"the border router rejected the pending dataset: {reason}"
            if reason
            else "the border router rejected the pending dataset"
        )
        self.reason = reason


class PendingDatasetOutcomeUnknownError(OTBRError):
    """Raised when a pending dataset write got no answer.

    A border router that registers the dataset with the Thread leader
    (https://github.com/openthread/ot-br-posix/pull/3582) answers 504 when
    the leader does not respond in time, and 409 "no longer attached" when
    the exchange with the leader was aborted after the dataset was sent (for
    instance because Thread stopped, or the router detached or changed its
    address), and a client can time out waiting for an answer itself. In
    each case the dataset may or may not have been accepted: a caller must
    treat the write as possibly in flight, the way it would a dropped
    connection, not as refused.
    """


# The detail a border router gives with a 409 when the exchange with the
# leader was aborted after the dataset was sent (OT_ERROR_ABORT): Thread
# stopped, the router detached or changed its address, or the leader sent a
# CoAP reset. The leader may have accepted the dataset before the answer was
# lost, so this is an unknown outcome rather than a rejection.
_PENDING_DATASET_ABORTED = "no longer attached"


def _rewrite_keys(data: Any, mapping: dict[str, str]) -> Any:
    """Recursively rename dict keys according to mapping; pass through others."""
    if not isinstance(data, dict):
        return data
    return {mapping.get(k, k): _rewrite_keys(v, mapping) for k, v in data.items()}


async def _error_reason(response: aiohttp.ClientResponse) -> str:
    """Return the reason the border router gave for an error, if any.

    The REST API answers with an RFC 7807 style JSON error object: `title` is
    the HTTP status phrase and the reason, if there is one, is the `detail`.
    A plain body is taken as it is.
    """
    text = (await response.text()).strip()
    try:
        error = json.loads(text)
    except ValueError:
        return text
    if not isinstance(error, dict):
        return text
    return str(error.get("detail") or "")


async def _raise_for_pending_dataset_status(response: aiohttp.ClientResponse) -> None:
    """Raise for the answers the two pending dataset writers share.

    Both write to the same endpoint and read its verdict the same way; one
    place keeps them from drifting apart.
    """
    if response.status == HTTPStatus.CONFLICT:
        reason = await _error_reason(response)
        if reason == _PENDING_DATASET_ABORTED:
            raise PendingDatasetOutcomeUnknownError(
                "the exchange with the leader was aborted before it answered"
            )
        raise PendingDatasetRejectedError(reason)
    if response.status == HTTPStatus.PRECONDITION_FAILED:
        raise PendingDatasetConflictError("a pending dataset is already in place")
    if response.status == HTTPStatus.GATEWAY_TIMEOUT:
        raise PendingDatasetOutcomeUnknownError("no response from the leader")
    if response.status not in (HTTPStatus.CREATED, HTTPStatus.OK):
        raise OTBRError(f"unexpected http status {response.status}")


class OTBR:  # pylint: disable=too-many-public-methods
    """Class to interact with the Open Thread Border Router REST API."""

    def __init__(
        self,
        url: str,
        session: aiohttp.ClientSession,
        timeout: int = 10,
        *,
        key_format: KeyFormat | None = None,
    ) -> None:
        """Initialize."""
        self._session = session
        self._url = url
        self._timeout = timeout
        self._key_format = key_format
        self._api_version: str | None | _UndefinedType = _UNDEFINED
        self._registers_pending_dataset = False

    async def _maybe_detect_key_format(self) -> None:
        """Probe the OTBR REST API to determine the JSON key format."""
        if self._key_format is not None:
            return

        response = await self._session.get(
            f"{self._url}/api/actions",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.OK:
            self._key_format = KeyFormat.CAMEL_CASE
        elif response.status == HTTPStatus.NOT_FOUND:
            self._key_format = KeyFormat.PASCAL_CASE
        else:
            raise OTBRError(
                f"could not detect OTBR version: unexpected http status "
                f"{response.status}"
            )

        _LOGGER.debug("Detected OTBR JSON key format: %s", self._key_format)

    def _encode(self, data: dict) -> dict:
        """Rewrite a camelCase body to the detected wire format."""
        if self._key_format == KeyFormat.PASCAL_CASE:
            return _rewrite_keys(data, _CAMEL_TO_PASCAL)
        return data

    def _decode(self, data: dict) -> dict:
        """Normalize a wire response body to camelCase."""

        # Runs unconditionally: camelCase keys aren't in the table so they pass through
        # untouched, while any PascalCase stragglers (full legacy or transition-era
        # leftovers like `Routers`) get fixed.
        return _rewrite_keys(data, _PASCAL_TO_CAMEL)

    async def factory_reset(self) -> None:
        """Factory reset the router."""
        await self._maybe_detect_key_format()
        response = await self._session.delete(
            f"{self._url}/node",
            timeout=aiohttp.ClientTimeout(total=10),
        )

        if response.status == HTTPStatus.METHOD_NOT_ALLOWED:
            raise FactoryResetNotSupportedError

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

    async def get_border_agent_id(self) -> bytes:
        """Get the border agent ID."""
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/ba-id",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            raise GetBorderAgentIdNotSupportedError

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            return bytes.fromhex(await response.json())
        except (ValueError, TypeError) as exc:
            raise OTBRError("unexpected API response") from exc

    async def set_enabled(self, enabled: bool) -> None:
        """Enable or disable the router."""
        await self._maybe_detect_key_format()
        response = await self._session.put(
            f"{self._url}/node/state",
            json="enable" if enabled else "disable",
            timeout=aiohttp.ClientTimeout(total=10),
        )

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

    async def get_active_dataset(self) -> ActiveDataSet | None:
        """Get current active operational dataset.

        Returns None if there is no active operational dataset.
        Raises if the http status is 400 or higher or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/dataset/active",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NO_CONTENT:
            return None

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            return ActiveDataSet.from_json(self._decode(await response.json()))
        except (json.JSONDecodeError, vol.Error) as exc:
            raise OTBRError("unexpected API response") from exc

    async def get_active_dataset_tlvs(self) -> bytes | None:
        """Get current active operational dataset in TLVS format, or None.

        Returns None if there is no active operational dataset.
        Raises if the http status is 400 or higher or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/dataset/active",
            headers={"Accept": "text/plain"},
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NO_CONTENT:
            return None

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            return bytes.fromhex(await response.text("ASCII"))
        except ValueError as exc:
            raise OTBRError("unexpected API response") from exc

    async def get_pending_dataset_tlvs(self) -> bytes | None:
        """Get current pending operational dataset in TLVS format, or None.

        Returns None if there is no pending operational dataset.
        Raises if the http status is 400 or higher or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/dataset/pending",
            headers={"Accept": "text/plain"},
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NO_CONTENT:
            return None

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            return bytes.fromhex(await response.text("ASCII"))
        except ValueError as exc:
            raise OTBRError("unexpected API response") from exc

    async def create_active_dataset(self, dataset: ActiveDataSet) -> None:
        """Create active operational dataset.

        The passed in ActiveDataSet does not need to be fully populated, any fields
        not set will be automatically set by the open thread border router.
        Raises if the http status is 400 or higher or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.put(
            f"{self._url}/node/dataset/active",
            json=self._encode(dataset.as_json()),
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.CONFLICT:
            raise ThreadNetworkActiveError
        if response.status not in (HTTPStatus.CREATED, HTTPStatus.OK):
            raise OTBRError(f"unexpected http status {response.status}")

    async def delete_active_dataset(self) -> None:
        """Delete active operational dataset."""
        await self._maybe_detect_key_format()
        response = await self._session.delete(
            f"{self._url}/node/dataset/active",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.CONFLICT:
            raise ThreadNetworkActiveError
        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

    async def _put_pending_dataset(self, **kwargs: Any) -> aiohttp.ClientResponse:
        """Send a pending dataset write, waiting for the leader's verdict.

        A timeout leaves the outcome unknown -- the request may have reached
        the router, which may have registered the dataset -- and is reported
        the way the router reports no answer from the leader. A timeout
        while still connecting is included on the safe side; the cause is
        chained for a caller that wants to tell them apart.
        """
        try:
            return await self._session.put(
                f"{self._url}/node/dataset/pending",
                timeout=aiohttp.ClientTimeout(
                    total=max(self._timeout, PENDING_DATASET_TIMEOUT)
                ),
                **kwargs,
            )
        except TimeoutError as exc:
            raise PendingDatasetOutcomeUnknownError(
                "no answer from the border router"
            ) from exc

    async def create_pending_dataset(self, dataset: PendingDataSet) -> None:
        """Create pending operational dataset.

        The passed in PendingDataSet does not need to be fully populated, any fields
        not set will be automatically set by the open thread border router.

        A write while a pending dataset is in flight is refused outright, for the
        same reasons set_pending_dataset_tlvs refuses it: superseding one races
        the delay timer on every device that already holds the old dataset, so a
        late replacement can split the mesh, and it would also silently undo
        whatever the in-flight dataset was doing, such as a channel change.

        The check runs locally first, and again on the border router for one
        that honors If-None-Match on this endpoint
        (https://github.com/openthread/ot-br-posix/pull/3552), where it is
        atomic with the write; older border routers ignore the header.

        Raises PendingDatasetConflictError when either check refuses the write,
        PendingDatasetRejectedError when the border router rejected it, with
        its reason if it gave one, PendingDatasetOutcomeUnknownError when the
        write got no answer -- from the leader, or at all -- so it may or may
        not have taken effect, and
        OTBRError if the http status is 400 or higher for any other reason
        or the response is invalid.
        """
        if await self.get_pending_dataset_tlvs() is not None:
            raise PendingDatasetConflictError("a pending dataset is already in place")
        await self._maybe_detect_key_format()
        response = await self._put_pending_dataset(
            json=self._encode(dataset.as_json()), headers={"If-None-Match": "*"}
        )

        await _raise_for_pending_dataset_status(response)

    async def delete_pending_dataset(self) -> None:
        """Delete pending operational dataset."""
        await self._maybe_detect_key_format()
        response = await self._session.delete(
            f"{self._url}/node/dataset/pending",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.CONFLICT:
            raise ThreadNetworkActiveError
        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

    async def set_active_dataset_tlvs(self, dataset: bytes) -> None:
        """Set current active operational dataset.

        Raises if the http status is 400 or higher or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.put(
            f"{self._url}/node/dataset/active",
            data=dataset.hex(),
            headers={"Content-Type": "text/plain"},
            timeout=aiohttp.ClientTimeout(total=10),
        )

        if response.status == HTTPStatus.CONFLICT:
            raise ThreadNetworkActiveError
        if response.status not in (HTTPStatus.CREATED, HTTPStatus.OK):
            raise OTBRError(f"unexpected http status {response.status}")

    async def set_pending_dataset_tlvs(self, dataset: bytes) -> None:
        """Set the pending operational dataset, when none is in place yet.

        A write while a pending dataset is in flight is refused outright.
        Superseding one is never safe to do implicitly: the replacement races
        the delay timer on every device that already holds the old dataset, so
        a late replacement can split the mesh, and it would also silently undo
        whatever the in-flight dataset was doing, such as a channel change.
        A caller that finds the write refused should surface that to whoever
        asked for it, not retry.

        The check runs locally first, and again on the border router for one
        that honors If-None-Match on this endpoint
        (https://github.com/openthread/ot-br-posix/pull/3552), where it is
        atomic with the write; older border routers ignore the header.

        Raises PendingDatasetConflictError when either check refuses the
        write, PendingDatasetRejectedError when the border router rejected
        it, with its reason if it gave one, PendingDatasetOutcomeUnknownError
        when the write got no answer -- from the leader, or at all -- so it
        may or may not have taken effect, and OTBRError if the http status is
        400 or higher for any other reason or the response is invalid.
        """
        if await self.get_pending_dataset_tlvs() is not None:
            raise PendingDatasetConflictError("a pending dataset is already in place")
        await self._maybe_detect_key_format()
        response = await self._put_pending_dataset(
            data=dataset.hex(),
            headers={"Content-Type": "text/plain", "If-None-Match": "*"},
        )

        await _raise_for_pending_dataset_status(response)

    async def set_channel(
        self, channel: int, delay: int = PENDING_DATASET_DELAY_TIMER
    ) -> None:
        """Change the channel

        Deprecated: this builds the pending dataset through the JSON model
        and sends no pending timestamp, so a border router that writes the
        pending dataset locally (see registers_pending_dataset_with_leader)
        does not register the change with the Thread leader.
        Change the channel in the active dataset TLVs, stamp the result with
        tlv_parser.pending_dataset and write it with set_pending_dataset_tlvs.

        The channel is changed by creating a new pending dataset based on the active
        dataset. If a pending dataset is already in place, create_pending_dataset
        refuses the write and raises PendingDatasetConflictError: stamping from the
        active dataset alone would make the mesh silently ignore it while the router
        accepts the write, and superseding the pending dataset would race its delay
        timer on devices that miss the update. The other answers of
        create_pending_dataset propagate as well: PendingDatasetRejectedError
        means the border router refused it, and PendingDatasetOutcomeUnknownError
        means the change may be on its way, not that it failed.
        """
        warnings.warn(
            "set_channel is deprecated, build the pending dataset with "
            "tlv_parser.pending_dataset and write it with "
            "set_pending_dataset_tlvs",
            DeprecationWarning,
            stacklevel=2,
        )
        if not 11 <= channel <= 26:
            raise OTBRError(f"invalid channel {channel}")
        if not (dataset := await self.get_active_dataset()):
            raise OTBRError("router has no active dataset")

        if dataset.active_timestamp and dataset.active_timestamp.seconds is not None:
            dataset.active_timestamp.seconds += 1
        else:
            dataset.active_timestamp = Timestamp(False, 1, 0)
        dataset.channel = channel
        pending_dataset = PendingDataSet(active_dataset=dataset, delay=delay)

        await self.create_pending_dataset(pending_dataset)

    async def get_extended_address(self) -> bytes:
        """Get extended address (EUI-64).

        Raises if the http status is not 200 or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/ext-address",
            headers={"Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            return bytes.fromhex(await response.json())
        except (ValueError, TypeError) as exc:
            raise OTBRError("unexpected API response") from exc

    async def get_ephemeral_key_enabled(self) -> bool:
        """Get whether the ephemeral key (ePSKc) feature is enabled.

        Raises EphemeralKeyNotSupportedError if the router does not support
        the ephemeral key feature.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/ba-epskc/state",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            raise EphemeralKeyNotSupportedError

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            return (await response.json()) == "enabled"
        except ValueError as exc:
            raise OTBRError("unexpected API response") from exc

    async def set_ephemeral_key_enabled(self, enabled: bool) -> None:
        """Enable or disable the ephemeral key (ePSKc) feature.

        The feature must be enabled before an ephemeral key can be activated.
        Raises EphemeralKeyNotSupportedError if the router does not support
        the ephemeral key feature.
        """
        await self._maybe_detect_key_format()
        response = await self._session.put(
            f"{self._url}/node/ba-epskc/state",
            json="enable" if enabled else "disable",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            raise EphemeralKeyNotSupportedError

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

    async def get_ephemeral_key_status(self) -> EphemeralKeyStatus:
        """Get the status of the current ephemeral key (ePSKc) session.

        Raises EphemeralKeyNotSupportedError if the router does not support
        the ephemeral key feature.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/ba-epskc/key",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            raise EphemeralKeyNotSupportedError

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            data = await response.json()
            return EphemeralKeyStatus(
                state=EphemeralKeyState(data["state"]), port=data["port"]
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise OTBRError("unexpected API response") from exc

    async def activate_ephemeral_key(
        self, lifetime: int | None = None, port: int | None = None
    ) -> EphemeralKeyActivationResult:
        """Generate and activate an ephemeral key (ePSKc).

        Returns the generated 9-digit Thread Administration Passcode (TAP)
        and the UDP port the border agent is listening on for the ePSKc
        session. `lifetime` is the key lifetime in milliseconds and `port`
        the UDP port to use; both default to the router's own defaults when
        omitted.

        Raises EphemeralKeyNotSupportedError if the router does not support
        the ephemeral key feature, and EphemeralKeyConflictError if the
        feature is disabled or a key is already active.
        """
        await self._maybe_detect_key_format()
        body: dict[str, int] = {}
        if lifetime is not None:
            body["lifetime"] = lifetime
        if port is not None:
            body["port"] = port

        response = await self._session.post(
            f"{self._url}/node/ba-epskc/key",
            json=body,
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            raise EphemeralKeyNotSupportedError
        if response.status == HTTPStatus.CONFLICT:
            raise EphemeralKeyConflictError
        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            data = await response.json()
            return EphemeralKeyActivationResult(tap=data["tap"], port=data["port"])
        except (ValueError, KeyError, TypeError) as exc:
            raise OTBRError("unexpected API response") from exc

    async def deactivate_ephemeral_key(self) -> None:
        """Deactivate the currently active ephemeral key (ePSKc), if any.

        Raises EphemeralKeyNotSupportedError if the router does not support
        the ephemeral key feature.
        """
        await self._maybe_detect_key_format()
        response = await self._session.delete(
            f"{self._url}/node/ba-epskc/key",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            raise EphemeralKeyNotSupportedError

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

    async def get_coprocessor_version(self) -> str:
        """Get the coprocessor firmware version.

        Raises if the http status is not 200 or if the response is invalid.
        """
        await self._maybe_detect_key_format()
        response = await self._session.get(
            f"{self._url}/node/coprocessor/version",
            headers={"Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            version = await response.json()
        except ValueError as exc:
            raise OTBRError("unexpected API response") from exc
        if not isinstance(version, str):
            raise OTBRError("unexpected API response")
        return version

    async def get_api_version(self) -> str | None:
        """Get the OTBR REST API's semantic version.

        Reads /.well-known/thread/br-rest (ot-br-posix PR #3330). Returns
        None on routers that don't expose it. Raises OTBRError if the
        endpoint exists but responds with an unexpected status or a
        malformed body.
        """
        if self._api_version is not _UNDEFINED:
            return self._api_version

        response = await self._session.get(
            f"{self._url}/.well-known/thread/br-rest",
            timeout=aiohttp.ClientTimeout(total=self._timeout),
        )

        if response.status == HTTPStatus.NOT_FOUND:
            self._api_version = None
            return None

        if response.status != HTTPStatus.OK:
            raise OTBRError(f"unexpected http status {response.status}")

        try:
            data = await response.json()
            api_version: str = data["api"]["version"]
        except (ValueError, KeyError, TypeError) as exc:
            raise OTBRError("unexpected API response") from exc

        self._api_version = api_version
        _LOGGER.debug("Detected OTBR REST API version: %s", api_version)
        return api_version

    async def registers_pending_dataset_with_leader(self) -> bool:
        """Return whether pending datasets are registered with the Thread leader.

        Such a router holds no copy of a pending dataset until the leader hands
        it back. Compares the API version's major, minor and patch numbers,
        ignoring a pre-release or build suffix. Only a positive answer is
        cached: otherwise the version is read again on the next call, so a
        router updated in the meantime is recognized. Raises OTBRError for an
        API version that cannot be parsed.
        """
        if self._registers_pending_dataset:
            return True

        # Drop a version cached by an earlier call, the router may have been
        # updated since.
        self._api_version = _UNDEFINED
        if (version := await self.get_api_version()) is None:
            return False
        if not isinstance(version, str) or not (
            match := _API_VERSION.fullmatch(version)
        ):
            raise OTBRError(f"unexpected API version {version!r}")
        parts = tuple(int(part or 0) for part in match.groups())
        self._registers_pending_dataset = parts >= _LEADER_REGISTRATION_API_VERSION
        return self._registers_pending_dataset
