"""Utility function to decode fields in _meshcop._udp.local. mDNS services.

The implementation is based on the Open Thread implementation:
https://github.com/openthread/openthread/blob/851a4d6b18330c7ea6a0aeb180d9fc0d45dab693/src/core/meshcop/border_agent_txt_data.hpp#L309
"""

from dataclasses import dataclass
from enum import IntEnum
from typing import Self

import bitstruct  # type: ignore[import]


class ConnectionMode(IntEnum):
    """Connection mode."""

    DISABLED = 0
    PSKC = 1
    PSKD = 2
    VENDOR = 3
    X509 = 4


class ThreadInterfaceStatus(IntEnum):
    """Thread interface status."""

    NOT_INITIALIZED = 0
    INITIALIZED = 1
    ACTIVE = 2


class Availability(IntEnum):
    """Availability."""

    INFREQUENT = 0
    HIGH = 1


class ThreadRole(IntEnum):
    """Thread role."""

    DISABLED_OR_DETACHED = 0
    CHILD = 1
    ROUTER = 2
    LEADER = 3


class MultiAilState(IntEnum):
    """Multi-AIL (Adjacent Infrastructure Link) detection state."""

    DISABLED = 0
    NOT_DETECTED = 1
    DETECTED = 2


# Most significant bit first. The upper 17 bits are not assigned; they are
# skipped rather than required to be zero, so a border router which sets a bit
# assigned later can still be decoded.
STATE_BITMAP_FORMAT = "p17b1u2b1u2b1b1u2u2u3"


@dataclass
class StateBitmap:  # pylint: disable=too-many-instance-attributes
    """State bitmap."""

    connection_mode: ConnectionMode
    thread_interface_status: ThreadInterfaceStatus
    availability: Availability
    is_active: bool
    is_primary: bool
    thread_role: ThreadRole = ThreadRole.DISABLED_OR_DETACHED
    epskc_supported: bool = False
    multi_ail_state: MultiAilState = MultiAilState.DISABLED
    admitter_supported: bool = False

    @classmethod
    def from_bytes(cls, data: bytes) -> Self:
        """Decode from bytes."""
        if len(data) != 4:
            raise ValueError("Incorrect length")
        (
            admitter_supported,
            multi_ail_state,
            epskc_supported,
            thread_role,
            is_primary,
            is_active,
            availability,
            thread_if_status,
            connection_mode,
        ) = bitstruct.unpack(STATE_BITMAP_FORMAT, data)
        return cls(
            connection_mode=ConnectionMode(connection_mode),
            thread_interface_status=ThreadInterfaceStatus(thread_if_status),
            availability=Availability(availability),
            is_active=is_active,
            is_primary=is_primary,
            thread_role=ThreadRole(thread_role),
            epskc_supported=epskc_supported,
            multi_ail_state=MultiAilState(multi_ail_state),
            admitter_supported=admitter_supported,
        )
