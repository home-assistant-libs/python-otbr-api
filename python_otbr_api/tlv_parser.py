"""Parse datasets TLV encoded as specified by Thread."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import IntEnum
import secrets
import struct
import logging

_LOGGER = logging.getLogger(__name__)


class TLVError(Exception):
    """TLV error."""


class MeshcopTLVType(IntEnum):
    """Types."""

    CHANNEL = 0
    PANID = 1
    EXTPANID = 2
    NETWORKNAME = 3
    PSKC = 4
    NETWORKKEY = 5
    NETWORK_KEY_SEQUENCE = 6
    MESHLOCALPREFIX = 7
    STEERING_DATA = 8
    BORDER_AGENT_RLOC = 9
    COMMISSIONER_ID = 10
    COMM_SESSION_ID = 11
    SECURITYPOLICY = 12
    GET = 13
    ACTIVETIMESTAMP = 14
    COMMISSIONER_UDP_PORT = 15
    STATE = 16
    JOINER_DTLS = 17
    JOINER_UDP_PORT = 18
    JOINER_IID = 19
    JOINER_RLOC = 20
    JOINER_ROUTER_KEK = 21
    DURATION = 23
    PROVISIONING_URL = 32
    VENDOR_NAME_TLV = 33
    VENDOR_MODEL_TLV = 34
    VENDOR_SW_VERSION_TLV = 35
    VENDOR_DATA_TLV = 36
    VENDOR_STACK_VERSION_TLV = 37
    UDP_ENCAPSULATION_TLV = 48
    IPV6_ADDRESS_TLV = 49
    PENDINGTIMESTAMP = 51
    DELAYTIMER = 52
    CHANNELMASK = 53
    COUNT = 54
    PERIOD = 55
    SCAN_DURATION = 56
    ENERGY_LIST = 57
    THREAD_DOMAIN_NAME = 59
    WAKEUP_CHANNEL = 74
    DISCOVERYREQUEST = 128
    DISCOVERYRESPONSE = 129
    JOINERADVERTISEMENT = 241


@dataclass
class MeshcopTLVItem:
    """Base class for TLV items."""

    tag: int
    data: bytes

    def __str__(self) -> str:
        """Return a string representation."""
        return self.data.hex()


@dataclass
class Channel(MeshcopTLVItem):
    """Channel."""

    channel: int = field(init=False)

    def __post_init__(self) -> None:
        """Decode the channel."""
        self.channel = int.from_bytes(self.data, "big")
        if not self.channel:
            raise TLVError(f"invalid channel '{self.channel}'")

    @classmethod
    def from_channel(cls, channel: int) -> Channel:
        """Construct a channel on channel page 0.

        Raises TLVError if the channel doesn't fit the wire format.
        """
        if not 0 < channel < 2**16:
            raise TLVError(f"invalid channel '{channel}'")
        return cls(MeshcopTLVType.CHANNEL, struct.pack("!BH", 0, channel))


@dataclass
class ChannelMask(MeshcopTLVItem):
    """Channel mask."""

    masks: dict[int, int] = field(init=False)

    def __post_init__(self) -> None:
        """Decode the mask of each channel page.

        In a decoded mask, bit n is set if channel n is in the mask. On the
        wire the bits are in reverse order, the first bit is channel 0.
        """
        self.masks = {}
        pos = 0
        while pos < len(self.data):
            if pos + 2 > len(self.data):
                raise TLVError(f"invalid channel mask '{self.data.hex()}'")
            page, length = self.data[pos], self.data[pos + 1]
            pos += 2
            if pos + length > len(self.data):
                raise TLVError(f"invalid channel mask '{self.data.hex()}'")
            wire_bits = f"{int.from_bytes(self.data[pos : pos + length], 'big'):b}"
            self.masks[page] = int(wire_bits.zfill(length * 8)[::-1] or "0", 2)
            pos += length

    @property
    def mask(self) -> int | None:
        """Return the mask of channel page 0, None if the page is absent."""
        return self.masks.get(0)


@dataclass
class NetworkName(MeshcopTLVItem):
    """Network name."""

    name: str = field(init=False)

    def __post_init__(self) -> None:
        """Decode the name."""
        try:
            self.name = self.data.decode()
        except UnicodeDecodeError as err:
            raise TLVError(f"invalid network name '{self.data.hex()}'") from err

    def __str__(self) -> str:
        return self.name


@dataclass
class SecurityPolicy(MeshcopTLVItem):  # pylint: disable=too-many-instance-attributes
    """Security policy."""

    rotation_time: int = field(init=False)
    obtain_network_key: bool = field(init=False)
    native_commissioning: bool = field(init=False)
    routers: bool = field(init=False)
    external_commissioning: bool = field(init=False)
    commercial_commissioning: bool = field(init=False)
    autonomous_enrollment: bool = field(init=False)
    network_key_provisioning: bool = field(init=False)
    to_ble_link: bool = field(init=False)
    non_ccm_routers: bool = field(init=False)
    version_threshold_for_routing: int = field(init=False)

    def __post_init__(self) -> None:
        """Decode the rotation time in hours and the flags.

        The flags are one byte up to Thread 1.1 and two bytes from Thread 1.2.
        Flags of an absent second byte get the values OpenThread assumes for
        them. Some flags are set on the wire when the feature is disabled.
        """
        if len(self.data) < 3:
            raise TLVError(f"invalid security policy '{self.data.hex()}'")
        self.rotation_time = int.from_bytes(self.data[:2], "big")
        flags = self.data[2]
        self.obtain_network_key = bool(flags & 0x80)
        self.native_commissioning = bool(flags & 0x40)
        self.routers = bool(flags & 0x20)
        self.external_commissioning = bool(flags & 0x10)
        self.commercial_commissioning = not flags & 0x04
        self.autonomous_enrollment = not flags & 0x02
        self.network_key_provisioning = not flags & 0x01
        self.to_ble_link = True
        self.non_ccm_routers = False
        self.version_threshold_for_routing = 0
        if len(self.data) > 3:
            flags = self.data[3]
            self.to_ble_link = bool(flags & 0x80)
            self.non_ccm_routers = not flags & 0x40
            self.version_threshold_for_routing = flags & 0x07


@dataclass
class Timestamp(MeshcopTLVItem):
    """Timestamp."""

    authoritative: bool = field(init=False)
    seconds: int = field(init=False)
    ticks: int = field(init=False)

    def __post_init__(self) -> None:
        """Decode the timestamp."""
        # The timestamps are packed in 8 bytes:
        # [seconds 48 bits][ticks 15 bits][authoritative flag 1 bit]
        try:
            unpacked: int = struct.unpack("!Q", self.data)[0]
        except struct.error as err:
            raise TLVError(f"invalid timestamp '{self.data.hex()}'") from err
        self.authoritative = bool(unpacked & 1)
        self.seconds = unpacked >> 16
        self.ticks = (unpacked >> 1) & 0x7FFF

    @classmethod
    def from_values(
        cls,
        tag: MeshcopTLVType,
        seconds: int,
        ticks: int = 0,
        authoritative: bool = False,
    ) -> Timestamp:
        """Construct a timestamp from its field values.

        Raises TLVError if seconds or ticks don't fit the wire format.
        """
        if not 0 <= seconds < 2**48:
            raise TLVError(f"timestamp seconds out of range: {seconds}")
        if not 0 <= ticks < 2**15:
            raise TLVError(f"timestamp ticks out of range: {ticks}")
        packed = (seconds << 16) | (ticks << 1) | int(authoritative)
        return cls(tag, struct.pack("!Q", packed))


@dataclass
class DelayTimer(MeshcopTLVItem):
    """Delay timer."""

    delay: int = field(init=False)

    def __post_init__(self) -> None:
        """Decode the delay in milliseconds.

        Raises TLVError if the data is not the four bytes the wire format
        defines, so a malformed delay timer is rejected instead of being
        accepted at whatever width it arrived with.
        """
        try:
            self.delay = struct.unpack("!L", self.data)[0]
        except struct.error as err:
            raise TLVError(f"invalid delay timer '{self.data.hex()}'") from err

    @classmethod
    def from_milliseconds(cls, delay: int) -> DelayTimer:
        """Construct a delay timer from a delay in milliseconds.

        Raises TLVError if the delay doesn't fit the wire format.
        """
        if not 0 <= delay < 2**32:
            raise TLVError(f"delay timer out of range: {delay}")
        return cls(MeshcopTLVType.DELAYTIMER, struct.pack("!L", delay))


# Delay Timer bounds for a Pending Operational Dataset, in milliseconds.
# Thread 1.4.1, section 8.11 (Parameters and Constants). The leader raises a
# lower delay to DELAY_TIMER_MINIMAL, or to DELAY_TIMER_DEFAULT when the
# Network Key changes (section 8.7.5.8, Leader Behavior).
# DELAY_TIMER_EXTENDED is what the spec recommends to a Commissioner changing
# the Network Key (section 8.7.4).
DELAY_TIMER_MINIMAL = 30 * 1000
DELAY_TIMER_DEFAULT = 5 * 60 * 1000
DELAY_TIMER_EXTENDED = 8 * 60 * 60 * 1000
MAX_DELAY_TIMER = 72 * 60 * 60 * 1000


def _timestamp(item: MeshcopTLVItem | None) -> Timestamp | None:
    """Return an item as a timestamp. Raises TLVError if it is not one."""
    if item is None or isinstance(item, Timestamp):
        return item
    return Timestamp(MeshcopTLVType.ACTIVETIMESTAMP, item.data)


def pending_dataset(
    dataset: dict[MeshcopTLVType | int, MeshcopTLVItem],
    delay: int,
    newer_than: Iterable[MeshcopTLVItem | None] = (),
) -> dict[MeshcopTLVType | int, MeshcopTLVItem]:
    """Return a dataset stamped to be sent as a pending dataset.

    The leader rejects a pending dataset without a pending timestamp ahead of
    the one it stores, and without an active timestamp above the network's
    unless the Network Key changes (Thread 1.4.1, section 8.7.5.8). newer_than
    takes the active timestamps of the networks the dataset goes to or
    replaces, None for a dataset without one. The active timestamp goes one
    second above the newest of these and the dataset's own, keeping the ticks
    and the authoritative flag of the dataset's own, and starts at one second
    when there is none. The pending timestamp matches it. The delay, in
    milliseconds, is written as given; DELAY_TIMER_DEFAULT and
    DELAY_TIMER_EXTENDED are the spec's. Raises TLVError for a timestamp that
    cannot be decoded or cannot go up.
    """
    own = _timestamp(dataset.get(MeshcopTLVType.ACTIVETIMESTAMP))
    stamps = [
        stamp
        for stamp in (own, *(_timestamp(item) for item in newer_than))
        if stamp is not None
    ]
    seconds = max((stamp.seconds for stamp in stamps), default=0) + 1
    ticks, authoritative = (
        (own.ticks, own.authoritative) if own is not None else (0, False)
    )
    pending = dict(dataset)
    pending[MeshcopTLVType.ACTIVETIMESTAMP] = Timestamp.from_values(
        MeshcopTLVType.ACTIVETIMESTAMP, seconds, ticks, authoritative
    )
    pending[MeshcopTLVType.PENDINGTIMESTAMP] = Timestamp.from_values(
        MeshcopTLVType.PENDINGTIMESTAMP, seconds, ticks
    )
    pending[MeshcopTLVType.DELAYTIMER] = DelayTimer.from_milliseconds(delay)
    return pending


# Channel mask of the 2.4 GHz channels 11 to 26: channel page 0, a mask length
# of 4 bytes, and the mask with channel 0 as its first bit.
_CHANNEL_MASK_2_4_GHZ = bytes.fromhex("0004001fffe0")
_CHANNELS_2_4_GHZ = range(11, 27)
# OpenThread's default security policy: a key rotation time of 672 hours, with
# obtaining the network key, native commissioning, routers and external
# commissioning enabled.
_DEFAULT_SECURITY_POLICY = bytes.fromhex("02a0f7f8")
_MAX_NETWORK_NAME_LENGTH = 16
_PAN_ID_BROADCAST = 0xFFFF


def new_network_dataset(
    network_name: str, channel: int, pan_id: int | None = None
) -> dict[MeshcopTLVType | int, MeshcopTLVItem]:
    """Return a complete active dataset for a new Thread network.

    The network key, the PSKc, the extended PAN ID, the mesh-local prefix
    and, unless given, the PAN ID are random. The active timestamp is one
    second, the channel mask covers the 2.4 GHz channels 11 to 26 and the
    security policy is OpenThread's default, like a network OpenThread creates
    itself. Raises TLVError for a network name that is empty, longer than 16
    bytes, not encodable as UTF-8 or has an ASCII control character, a channel
    outside the channel mask or a PAN ID that is out of range or the broadcast
    PAN ID.
    """
    try:
        name = network_name.encode()
    except UnicodeEncodeError as err:
        raise TLVError(f"invalid network name {network_name!r}") from err
    if not 0 < len(name) <= _MAX_NETWORK_NAME_LENGTH or any(
        byte < 0x20 or byte == 0x7F for byte in name
    ):
        raise TLVError(f"invalid network name {network_name!r}")
    if channel not in _CHANNELS_2_4_GHZ:
        raise TLVError(f"invalid channel '{channel}'")
    if pan_id is None:
        pan_id = secrets.randbelow(_PAN_ID_BROADCAST)
    elif not 0 <= pan_id < _PAN_ID_BROADCAST:
        raise TLVError(f"invalid PAN ID '{pan_id}'")
    items: list[MeshcopTLVItem] = [
        Timestamp.from_values(MeshcopTLVType.ACTIVETIMESTAMP, 1),
        Channel.from_channel(channel),
        MeshcopTLVItem(MeshcopTLVType.CHANNELMASK, _CHANNEL_MASK_2_4_GHZ),
        MeshcopTLVItem(MeshcopTLVType.EXTPANID, secrets.token_bytes(8)),
        MeshcopTLVItem(
            MeshcopTLVType.MESHLOCALPREFIX, b"\xfd" + secrets.token_bytes(7)
        ),
        MeshcopTLVItem(MeshcopTLVType.NETWORKKEY, secrets.token_bytes(16)),
        NetworkName(MeshcopTLVType.NETWORKNAME, name),
        MeshcopTLVItem(MeshcopTLVType.PANID, struct.pack("!H", pan_id)),
        MeshcopTLVItem(MeshcopTLVType.PSKC, secrets.token_bytes(16)),
        MeshcopTLVItem(MeshcopTLVType.SECURITYPOLICY, _DEFAULT_SECURITY_POLICY),
    ]
    return {item.tag: _parse_item(item.tag, item.data) for item in items}


def _encode_item(item: MeshcopTLVItem) -> bytes:
    """Encode a dataset item to TLV format."""
    data_len = len(item.data)
    return struct.pack(f"!BB{data_len}s", item.tag, data_len, item.data)


def encode_tlv(items: dict[MeshcopTLVType | int, MeshcopTLVItem]) -> str:
    """Encode a TLV encoded dataset to a hex string.

    Raises if the TLV is invalid.
    """
    result = b""

    for item in items.values():
        result += _encode_item(item)

    return result.hex()


_ITEM_TYPES: dict[int, type[MeshcopTLVItem]] = {
    MeshcopTLVType.ACTIVETIMESTAMP: Timestamp,
    MeshcopTLVType.CHANNEL: Channel,
    MeshcopTLVType.CHANNELMASK: ChannelMask,
    MeshcopTLVType.DELAYTIMER: DelayTimer,
    MeshcopTLVType.NETWORKNAME: NetworkName,
    MeshcopTLVType.PENDINGTIMESTAMP: Timestamp,
    MeshcopTLVType.SECURITYPOLICY: SecurityPolicy,
}


def _parse_item(tag: MeshcopTLVType | int, data: bytes) -> MeshcopTLVItem:
    """Parse a TLV encoded dataset item."""
    return _ITEM_TYPES.get(tag, MeshcopTLVItem)(tag, data)


def parse_tlv(data: str) -> dict[MeshcopTLVType | int, MeshcopTLVItem]:
    """Parse a TLV encoded dataset.

    Raises if the TLV is invalid.
    """
    try:
        data_bytes = bytes.fromhex(data)
    except ValueError as err:
        raise TLVError("invalid tlvs") from err
    result = {}
    pos = 0
    length = len(data_bytes)

    while pos < length:
        if pos + 2 > length:
            raise TLVError("truncated tlv header")

        raw_tag = data_bytes[pos]
        pos += 1

        # Unknown tags should still be passed through
        tag: MeshcopTLVType | int

        try:
            tag = MeshcopTLVType(raw_tag)
        except ValueError:
            tag = raw_tag

        _len = data_bytes[pos]
        pos += 1

        if pos + _len > length:
            raise TLVError(f"expected {_len} bytes for tag {tag!r}, got {length - pos}")

        val = data_bytes[pos : pos + _len]
        pos += _len

        # Log unknown TLVs by type and length only: the value may hold
        # network credentials, which don't belong in the log.
        if not isinstance(tag, MeshcopTLVType):
            _LOGGER.warning("unknown TLV type %d (%d bytes)", raw_tag, _len)

        if tag in result:
            raise TLVError(f"duplicated tag {tag!r}")
        result[tag] = _parse_item(tag, val)
    return result
