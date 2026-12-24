"""Test the Thread TLV parser."""

from unittest.mock import patch

import pytest

from python_otbr_api.tlv_parser import (
    DELAY_TIMER_DEFAULT,
    DELAY_TIMER_EXTENDED,
    DELAY_TIMER_MINIMAL,
    MAX_DELAY_TIMER,
    Timestamp,
    Channel,
    ChannelMask,
    DelayTimer,
    MeshcopTLVItem,
    MeshcopTLVType,
    NetworkName,
    SecurityPolicy,
    TLVError,
    encode_tlv,
    parse_tlv,
    new_network_dataset,
    pending_dataset,
)

# Shared dataset covering the newly added Meshcop TLV types.
NEW_MESHCOP_DATASET: dict[MeshcopTLVType | int, MeshcopTLVItem] = {
    MeshcopTLVType.DURATION: MeshcopTLVItem(
        MeshcopTLVType.DURATION, bytes.fromhex("05")
    ),
    MeshcopTLVType.PROVISIONING_URL: MeshcopTLVItem(
        MeshcopTLVType.PROVISIONING_URL, "test".encode()
    ),
    MeshcopTLVType.VENDOR_NAME_TLV: MeshcopTLVItem(
        MeshcopTLVType.VENDOR_NAME_TLV, "ACME".encode()
    ),
    MeshcopTLVType.UDP_ENCAPSULATION_TLV: MeshcopTLVItem(
        MeshcopTLVType.UDP_ENCAPSULATION_TLV, bytes.fromhex("beef")
    ),
    MeshcopTLVType.IPV6_ADDRESS_TLV: MeshcopTLVItem(
        MeshcopTLVType.IPV6_ADDRESS_TLV,
        bytes.fromhex("20010db8000000000000000000000001"),
    ),
    MeshcopTLVType.PENDINGTIMESTAMP: Timestamp(
        MeshcopTLVType.PENDINGTIMESTAMP, bytes.fromhex("0000000000010000")
    ),
    MeshcopTLVType.DELAYTIMER: DelayTimer(
        MeshcopTLVType.DELAYTIMER, bytes.fromhex("00001388")
    ),
    MeshcopTLVType.COUNT: MeshcopTLVItem(MeshcopTLVType.COUNT, bytes.fromhex("03")),
    MeshcopTLVType.PERIOD: MeshcopTLVItem(MeshcopTLVType.PERIOD, bytes.fromhex("0032")),
    MeshcopTLVType.SCAN_DURATION: MeshcopTLVItem(
        MeshcopTLVType.SCAN_DURATION, bytes.fromhex("04")
    ),
    MeshcopTLVType.ENERGY_LIST: MeshcopTLVItem(
        MeshcopTLVType.ENERGY_LIST, bytes.fromhex("010203")
    ),
    MeshcopTLVType.THREAD_DOMAIN_NAME: MeshcopTLVItem(
        MeshcopTLVType.THREAD_DOMAIN_NAME, "home".encode()
    ),
    MeshcopTLVType.DISCOVERYREQUEST: MeshcopTLVItem(
        MeshcopTLVType.DISCOVERYREQUEST, bytes.fromhex("00")
    ),
    MeshcopTLVType.DISCOVERYRESPONSE: MeshcopTLVItem(
        MeshcopTLVType.DISCOVERYRESPONSE, bytes.fromhex("01")
    ),
    MeshcopTLVType.JOINERADVERTISEMENT: MeshcopTLVItem(
        MeshcopTLVType.JOINERADVERTISEMENT, bytes.fromhex("02")
    ),
}

# Expected TLV hex for NEW_MESHCOP_DATASET; order follows the dict insertion order.
NEW_MESHCOP_DATASET_HEX = (
    "170105200474657374210441434d453002beef311020010db8000000000000000000000001"
    "330800000000000100003404000013883601033702003238010439030102033b04686f6d65"
    "800100810101f10102"
)


def test_encode_tlv() -> None:
    """Test the TLV parser."""
    dataset = {
        MeshcopTLVType.ACTIVETIMESTAMP: MeshcopTLVItem(
            MeshcopTLVType.ACTIVETIMESTAMP, bytes.fromhex("0000000000010000")
        ),
        MeshcopTLVType.CHANNEL: MeshcopTLVItem(
            MeshcopTLVType.CHANNEL, bytes.fromhex("00000f")
        ),
        MeshcopTLVType.CHANNELMASK: MeshcopTLVItem(
            MeshcopTLVType.CHANNELMASK, bytes.fromhex("0004001fffe0")
        ),
        MeshcopTLVType.EXTPANID: MeshcopTLVItem(
            MeshcopTLVType.EXTPANID, bytes.fromhex("1111111122222222")
        ),
        MeshcopTLVType.MESHLOCALPREFIX: MeshcopTLVItem(
            MeshcopTLVType.MESHLOCALPREFIX, bytes.fromhex("fdad70bfe5aa15dd")
        ),
        MeshcopTLVType.NETWORKKEY: MeshcopTLVItem(
            MeshcopTLVType.NETWORKKEY, bytes.fromhex("00112233445566778899aabbccddeeff")
        ),
        MeshcopTLVType.NETWORKNAME: NetworkName(
            MeshcopTLVType.NETWORKNAME, "OpenThreadDemo".encode()
        ),
        MeshcopTLVType.PANID: MeshcopTLVItem(
            MeshcopTLVType.PANID, bytes.fromhex("1234")
        ),
        MeshcopTLVType.PSKC: MeshcopTLVItem(
            MeshcopTLVType.PSKC, bytes.fromhex("445f2b5ca6f2a93a55ce570a70efeecb")
        ),
        MeshcopTLVType.SECURITYPOLICY: MeshcopTLVItem(
            MeshcopTLVType.SECURITYPOLICY, bytes.fromhex("02a0f7f8")
        ),
        189: MeshcopTLVItem(189, bytes.fromhex("abcdef")),
    }
    dataset_tlv = encode_tlv(dataset)
    assert (
        dataset_tlv
        == (
            "0E080000000000010000000300000F35060004001FFFE0020811111111222222220708FDAD"
            "70BFE5AA15DD051000112233445566778899AABBCCDDEEFF030E4F70656E54687265616444"
            "656D6F010212340410445F2B5CA6F2A93A55CE570A70EFEECB0C0402A0F7F8BD03ABCDEF"
        ).lower()
    )

    encoded_new_types = encode_tlv(NEW_MESHCOP_DATASET)
    assert encoded_new_types == NEW_MESHCOP_DATASET_HEX


def test_parse_tlv() -> None:
    """Test the TLV parser."""
    dataset_tlv = (
        "0E080000000000010000000300000F35060004001FFFE0020811111111222222220708FDAD70BF"
        "E5AA15DD051000112233445566778899AABBCCDDEEFF030E4F70656E54687265616444656D6F01"
        "0212340410445F2B5CA6F2A93A55CE570A70EFEECB0C0402A0F7F8BD03ABCDEF"
    )
    dataset = parse_tlv(dataset_tlv)
    assert dataset == {
        MeshcopTLVType.CHANNEL: Channel(
            MeshcopTLVType.CHANNEL, bytes.fromhex("00000f")
        ),
        MeshcopTLVType.PANID: MeshcopTLVItem(
            MeshcopTLVType.PANID, bytes.fromhex("1234")
        ),
        MeshcopTLVType.EXTPANID: MeshcopTLVItem(
            MeshcopTLVType.EXTPANID, bytes.fromhex("1111111122222222")
        ),
        MeshcopTLVType.NETWORKNAME: NetworkName(
            MeshcopTLVType.NETWORKNAME, "OpenThreadDemo".encode()
        ),
        MeshcopTLVType.PSKC: MeshcopTLVItem(
            MeshcopTLVType.PSKC, bytes.fromhex("445f2b5ca6f2a93a55ce570a70efeecb")
        ),
        MeshcopTLVType.NETWORKKEY: MeshcopTLVItem(
            MeshcopTLVType.NETWORKKEY, bytes.fromhex("00112233445566778899aabbccddeeff")
        ),
        MeshcopTLVType.MESHLOCALPREFIX: MeshcopTLVItem(
            MeshcopTLVType.MESHLOCALPREFIX, bytes.fromhex("fdad70bfe5aa15dd")
        ),
        MeshcopTLVType.SECURITYPOLICY: SecurityPolicy(
            MeshcopTLVType.SECURITYPOLICY, bytes.fromhex("02a0f7f8")
        ),
        MeshcopTLVType.ACTIVETIMESTAMP: Timestamp(
            MeshcopTLVType.ACTIVETIMESTAMP, bytes.fromhex("0000000000010000")
        ),
        MeshcopTLVType.CHANNELMASK: ChannelMask(
            MeshcopTLVType.CHANNELMASK, bytes.fromhex("0004001fffe0")
        ),
        189: MeshcopTLVItem(189, bytes.fromhex("abcdef")),
    }

    parsed_new_types = parse_tlv(NEW_MESHCOP_DATASET_HEX)
    assert parsed_new_types == NEW_MESHCOP_DATASET


def test_parse_tlv_with_wakeup_channel() -> None:
    """Test the TLV parser from a (truncated) dataset from an Apple BR."""
    dataset_tlv = (
        "0e08000065901a07000000030000194a0300000f35060004001fffc003104d79486f6d65313233"
        "31323331323334"
    )
    dataset = parse_tlv(dataset_tlv)
    assert dataset == {
        MeshcopTLVType.ACTIVETIMESTAMP: Timestamp(
            MeshcopTLVType.ACTIVETIMESTAMP, bytes.fromhex("000065901a070000")
        ),
        MeshcopTLVType.CHANNEL: Channel(
            MeshcopTLVType.CHANNEL, bytes.fromhex("000019")
        ),
        MeshcopTLVType.WAKEUP_CHANNEL: MeshcopTLVItem(
            MeshcopTLVType.WAKEUP_CHANNEL, bytes.fromhex("00000f")
        ),
        MeshcopTLVType.CHANNELMASK: ChannelMask(
            MeshcopTLVType.CHANNELMASK, bytes.fromhex("0004001fffc0")
        ),
        MeshcopTLVType.NETWORKNAME: NetworkName(
            MeshcopTLVType.NETWORKNAME, "MyHome1231231234".encode()
        ),
    }


@pytest.mark.parametrize(
    "tlv, error, msg",
    (
        (
            "killevippen",
            TLVError,
            "invalid tlvs",
        ),
        (
            "FF",
            TLVError,
            "truncated tlv header",
        ),
        (
            "FF01",
            TLVError,
            "expected 1 bytes for tag 255, got 0",
        ),
        (
            "030E4F70656E54687265616444656D",
            TLVError,
            "expected 14 bytes for tag <MeshcopTLVType.NETWORKNAME: 3>, got 13",
        ),
        (
            "030E4F70656E54687265616444656DFF",
            TLVError,
            "invalid network name '4f70656e54687265616444656dff'",
        ),
    ),
)
def test_parse_tlv_error(tlv, error, msg) -> None:
    """Test the TLV parser error handling."""
    with pytest.raises(error, match=msg):
        parse_tlv(tlv)


@pytest.mark.parametrize(
    ("data", "masks", "mask"),
    [
        # Channels 11 to 26 on channel page 0
        ("0004001fffe0", {0: 0x07FFF800}, 0x07FFF800),
        ("000400000001", {0: 0x80000000}, 0x80000000),
        ("000480000000", {0: 0x00000001}, 0x00000001),
        ("0004001fffe00204ffe00000", {0: 0x07FFF800, 2: 0x000007FF}, 0x07FFF800),
        ("0204ffe00000", {2: 0x000007FF}, None),
        ("00028000", {0: 0x0001}, 0x0001),
        ("0000", {0: 0}, 0),
        ("", {}, None),
    ],
)
def test_channel_mask(data: str, masks: dict[int, int], mask: int | None) -> None:
    """Test decoding a channel mask."""
    channel_mask = parse_tlv(f"35{len(data) // 2:02x}{data}")[
        MeshcopTLVType.CHANNELMASK
    ]
    assert isinstance(channel_mask, ChannelMask)
    assert channel_mask.data == bytes.fromhex(data)
    assert channel_mask.masks == masks
    assert channel_mask.mask == mask


@pytest.mark.parametrize("data", ["00", "0004001fff", "0004001fffe002"])
def test_channel_mask_invalid_data(data: str) -> None:
    """Test a truncated channel mask is rejected."""
    with pytest.raises(TLVError, match=f"invalid channel mask '{data}'"):
        parse_tlv(f"35{len(data) // 2:02x}{data}")


def test_security_policy() -> None:
    """Test decoding the security policy OpenThread creates a network with."""
    security_policy = parse_tlv("0c0402a0f7f8")[MeshcopTLVType.SECURITYPOLICY]
    assert isinstance(security_policy, SecurityPolicy)
    assert security_policy.data == bytes.fromhex("02a0f7f8")
    assert security_policy.rotation_time == 672
    assert security_policy.obtain_network_key is True
    assert security_policy.native_commissioning is True
    assert security_policy.routers is True
    assert security_policy.external_commissioning is True
    assert security_policy.commercial_commissioning is False
    assert security_policy.autonomous_enrollment is False
    assert security_policy.network_key_provisioning is False
    assert security_policy.to_ble_link is True
    assert security_policy.non_ccm_routers is False
    assert security_policy.version_threshold_for_routing == 0


def test_security_policy_inverted_flags() -> None:
    """Test decoding a security policy with every flag bit flipped."""
    security_policy = parse_tlv("0c0400020803")[MeshcopTLVType.SECURITYPOLICY]
    assert isinstance(security_policy, SecurityPolicy)
    assert security_policy.rotation_time == 2
    assert security_policy.obtain_network_key is False
    assert security_policy.native_commissioning is False
    assert security_policy.routers is False
    assert security_policy.external_commissioning is False
    assert security_policy.commercial_commissioning is True
    assert security_policy.autonomous_enrollment is True
    assert security_policy.network_key_provisioning is True
    assert security_policy.to_ble_link is False
    assert security_policy.non_ccm_routers is True
    assert security_policy.version_threshold_for_routing == 3


def test_security_policy_single_flags_byte() -> None:
    """Test decoding a Thread 1.1 security policy, with one byte of flags."""
    security_policy = parse_tlv("0c0302a0f7")[MeshcopTLVType.SECURITYPOLICY]
    assert isinstance(security_policy, SecurityPolicy)
    assert security_policy.rotation_time == 672
    assert security_policy.routers is True
    assert security_policy.commercial_commissioning is False
    assert security_policy.to_ble_link is True
    assert security_policy.non_ccm_routers is False
    assert security_policy.version_threshold_for_routing == 0


@pytest.mark.parametrize("data", ["", "02a0"])
def test_security_policy_invalid_data(data: str) -> None:
    """Test a security policy without flags is rejected."""
    with pytest.raises(TLVError, match=f"invalid security policy '{data}'"):
        parse_tlv(f"0c{len(data) // 2:02x}{data}")


def test_timestamp_parsing_full_integrity() -> None:
    """
    Test parsing of a timestamp with mixed values for seconds, ticks, and authoritative.

    We construct a value to ensure no bit overlap:
    - Seconds: 400 (0x190)
    - Ticks: 32767 (0x7FFF, Max value to catch the masking bug)
    - Authoritative: True (1)

    Hex Construction:
    - Seconds (48 bits): 00 00 00 00 01 90
    - Ticks/Auth (16 bits):
      (Ticks << 1) | Auth
      (0x7FFF << 1) | 1  =>  0xFFFE | 1  =>  0xFFFF

    Combined Hex: 000000000190FFFF
    """
    timestamp_data = bytes.fromhex("000000000190FFFF")
    timestamp = Timestamp(MeshcopTLVType.ACTIVETIMESTAMP, timestamp_data)

    # 1. Check Seconds: Ensures the upper 48 bits are shifted correctly
    assert timestamp.seconds == 400

    # 2. Check Ticks: Ensures the mask is 0x7FFF (32767)
    assert timestamp.ticks == 32767

    # 3. Check Authoritative: Ensures the lowest bit is read correctly
    assert timestamp.authoritative is True


def test_timestamp_from_values() -> None:
    """Test constructing a timestamp from field values."""
    timestamp = Timestamp.from_values(
        MeshcopTLVType.ACTIVETIMESTAMP, seconds=400, ticks=32767, authoritative=True
    )
    assert timestamp.data == bytes.fromhex("000000000190FFFF")
    assert timestamp.seconds == 400
    assert timestamp.ticks == 32767
    assert timestamp.authoritative is True

    pending = Timestamp.from_values(MeshcopTLVType.PENDINGTIMESTAMP, seconds=1)
    assert pending.tag == MeshcopTLVType.PENDINGTIMESTAMP
    assert pending.data == bytes.fromhex("0000000000010000")
    assert pending.ticks == 0
    assert pending.authoritative is False

    # The largest encodable timestamp survives a roundtrip
    ceiling = Timestamp.from_values(
        MeshcopTLVType.ACTIVETIMESTAMP, seconds=2**48 - 1, ticks=2**15 - 1
    )
    assert ceiling.seconds == 2**48 - 1
    assert ceiling.ticks == 2**15 - 1


@pytest.mark.parametrize(
    ("seconds", "ticks", "msg"),
    (
        (2**48, 0, "timestamp seconds out of range"),
        (-1, 0, "timestamp seconds out of range"),
        (0, 2**15, "timestamp ticks out of range"),
        (0, -1, "timestamp ticks out of range"),
    ),
)
def test_timestamp_from_values_out_of_range(seconds, ticks, msg) -> None:
    """Test constructing a timestamp from values which don't fit the wire format."""
    with pytest.raises(TLVError, match=msg):
        Timestamp.from_values(
            MeshcopTLVType.ACTIVETIMESTAMP, seconds=seconds, ticks=ticks
        )


def test_timestamp_invalid_data() -> None:
    """Test a malformed timestamp raises TLVError, not struct.error."""
    with pytest.raises(TLVError, match="invalid timestamp '00'"):
        Timestamp(MeshcopTLVType.ACTIVETIMESTAMP, bytes.fromhex("00"))
    # Also via the parser, as it would arrive from user supplied TLVs
    with pytest.raises(TLVError, match="invalid timestamp '00000000000100'"):
        parse_tlv("0E0700000000000100")


def test_pending_timestamp_and_delay_timer_parsed() -> None:
    """Test PENDINGTIMESTAMP and DELAYTIMER decode to typed items."""
    dataset = parse_tlv("33080000000000010000340400006699")
    pending = dataset[MeshcopTLVType.PENDINGTIMESTAMP]
    assert isinstance(pending, Timestamp)
    assert pending.seconds == 1
    delay = dataset[MeshcopTLVType.DELAYTIMER]
    assert isinstance(delay, DelayTimer)
    assert delay.delay == 0x6699


def test_delay_timer_from_milliseconds() -> None:
    """Test constructing a delay timer from a delay in milliseconds."""
    delay = DelayTimer.from_milliseconds(5 * 60 * 1000)
    assert delay.tag == MeshcopTLVType.DELAYTIMER
    assert delay.data == bytes.fromhex("000493E0")
    assert delay.delay == 300000
    assert encode_tlv({MeshcopTLVType.DELAYTIMER: delay}) == "3404000493e0"


@pytest.mark.parametrize("delay", (2**32, -1))
def test_delay_timer_out_of_range(delay) -> None:
    """Test constructing a delay timer which doesn't fit the wire format."""
    with pytest.raises(TLVError, match="delay timer out of range"):
        DelayTimer.from_milliseconds(delay)


def test_delay_timer_invalid_data() -> None:
    """Test a malformed delay timer raises TLVError, not struct.error."""
    with pytest.raises(TLVError, match="invalid delay timer '00'"):
        DelayTimer(MeshcopTLVType.DELAYTIMER, bytes.fromhex("00"))
    # Also via the parser, as it would arrive from user supplied TLVs
    with pytest.raises(TLVError, match="invalid delay timer '000000'"):
        parse_tlv("3403000000")


def test_unknown_tlv_value_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Test the unknown-TLV warning does not log the value."""
    parse_tlv("BD03ABCDEF")
    assert "unknown TLV type 189 (3 bytes)" in caplog.text
    assert "abcdef" not in caplog.text.lower()


ACTIVE_DATASET = parse_tlv(
    "0E080000000000010000000300000F35060004001FFFE0020811111111222222220708FDAD"
    "70BFE5AA15DD051000112233445566778899AABBCCDDEEFF030E4F70656E54687265616444"
    "656D6F010212340410445F2B5CA6F2A93A55CE570A70EFEECB0C0402A0F7F8"
)
CHANGED_TAGS = {
    MeshcopTLVType.CHANNEL,
    MeshcopTLVType.ACTIVETIMESTAMP,
    MeshcopTLVType.PENDINGTIMESTAMP,
    MeshcopTLVType.DELAYTIMER,
}


def test_channel_from_channel() -> None:
    """A channel is encoded on channel page 0."""
    channel = Channel.from_channel(26)
    assert channel.data == bytes.fromhex("00001a")
    assert channel.channel == 26


@pytest.mark.parametrize("channel", [0, 2**16])
def test_channel_from_channel_out_of_range(channel: int) -> None:
    """A channel that doesn't fit the wire format is refused."""
    with pytest.raises(TLVError):
        Channel.from_channel(channel)


def _stamp(seconds: int, ticks: int = 0, authoritative: bool = False) -> Timestamp:
    return Timestamp.from_values(
        MeshcopTLVType.ACTIVETIMESTAMP, seconds, ticks, authoritative
    )


def test_delay_timer_constants() -> None:
    """Test the delay timer constants are the spec's and fit a delay timer TLV."""
    assert DELAY_TIMER_MINIMAL == 30 * 1000
    assert DELAY_TIMER_DEFAULT == 5 * 60 * 1000
    assert DELAY_TIMER_EXTENDED == 8 * 60 * 60 * 1000
    assert MAX_DELAY_TIMER == 72 * 60 * 60 * 1000
    for delay in (
        DELAY_TIMER_MINIMAL,
        DELAY_TIMER_DEFAULT,
        DELAY_TIMER_EXTENDED,
        MAX_DELAY_TIMER,
    ):
        assert DelayTimer.from_milliseconds(delay).delay == delay


def test_pending_dataset() -> None:
    """Stamped above every timestamp given, keeping the dataset's own ticks."""
    dataset = dict(ACTIVE_DATASET)
    dataset[MeshcopTLVType.ACTIVETIMESTAMP] = _stamp(7, ticks=5, authoritative=True)
    dataset[0x7F] = MeshcopTLVItem(0x7F, b"\x01")

    pending = pending_dataset(dataset, 1234, [_stamp(40, ticks=9), None, _stamp(12)])

    stamp = pending[MeshcopTLVType.ACTIVETIMESTAMP]
    assert isinstance(stamp, Timestamp)
    assert (stamp.seconds, stamp.ticks, stamp.authoritative) == (41, 5, True)
    pending_stamp = pending[MeshcopTLVType.PENDINGTIMESTAMP]
    assert isinstance(pending_stamp, Timestamp)
    assert (pending_stamp.seconds, pending_stamp.ticks) == (41, 5)
    delay = pending[MeshcopTLVType.DELAYTIMER]
    assert isinstance(delay, DelayTimer)
    assert delay.delay == 1234
    assert {k: v for k, v in pending.items() if k not in CHANGED_TAGS} == {
        k: v for k, v in dataset.items() if k not in CHANGED_TAGS
    }
    assert dataset[MeshcopTLVType.ACTIVETIMESTAMP] == _stamp(7, 5, True)
    assert parse_tlv(encode_tlv(pending)) == pending


def test_pending_dataset_own_timestamp_newest() -> None:
    """The dataset's own timestamp counts when it is the newest."""
    dataset = dict(ACTIVE_DATASET)
    dataset[MeshcopTLVType.ACTIVETIMESTAMP] = _stamp(50)

    pending = pending_dataset(dataset, 1234, [_stamp(40)])

    stamp = pending[MeshcopTLVType.ACTIVETIMESTAMP]
    assert isinstance(stamp, Timestamp)
    assert stamp.seconds == 51


def test_pending_dataset_without_timestamps() -> None:
    """Without any timestamp the dataset is stamped from one second."""
    dataset = dict(ACTIVE_DATASET)
    del dataset[MeshcopTLVType.ACTIVETIMESTAMP]

    pending = pending_dataset(dataset, 1234)

    stamp = pending[MeshcopTLVType.ACTIVETIMESTAMP]
    assert isinstance(stamp, Timestamp)
    assert (stamp.seconds, stamp.ticks, stamp.authoritative) == (1, 0, False)


def test_pending_dataset_without_own_timestamp() -> None:
    """Without its own timestamp the ticks start at zero, non-authoritative."""
    dataset = dict(ACTIVE_DATASET)
    del dataset[MeshcopTLVType.ACTIVETIMESTAMP]

    pending = pending_dataset(dataset, 1234, [_stamp(9, ticks=3, authoritative=True)])

    stamp = pending[MeshcopTLVType.ACTIVETIMESTAMP]
    assert isinstance(stamp, Timestamp)
    assert (stamp.seconds, stamp.ticks, stamp.authoritative) == (10, 0, False)


def test_pending_dataset_exhausted_timestamp() -> None:
    """A timestamp given that cannot be stepped above is refused."""
    with pytest.raises(TLVError):
        pending_dataset(ACTIVE_DATASET, 1234, [_stamp(2**48 - 1)])


def test_pending_dataset_invalid_delay() -> None:
    """A delay that does not fit the wire format is refused."""
    with pytest.raises(TLVError):
        pending_dataset(ACTIVE_DATASET, 2**32)


def test_pending_dataset_undecoded_timestamps() -> None:
    """Timestamps not yet decoded are decoded."""
    dataset = dict(ACTIVE_DATASET)
    dataset[MeshcopTLVType.ACTIVETIMESTAMP] = MeshcopTLVItem(
        MeshcopTLVType.ACTIVETIMESTAMP, _stamp(7, ticks=5, authoritative=True).data
    )
    newer = MeshcopTLVItem(MeshcopTLVType.ACTIVETIMESTAMP, _stamp(12).data)

    pending = pending_dataset(dataset, 1234, [newer])

    stamp = pending[MeshcopTLVType.ACTIVETIMESTAMP]
    assert isinstance(stamp, Timestamp)
    assert (stamp.seconds, stamp.ticks, stamp.authoritative) == (13, 5, True)


@pytest.mark.parametrize("own", [True, False])
def test_pending_dataset_invalid_timestamp(own: bool) -> None:
    """A timestamp that cannot be decoded is refused."""
    invalid = MeshcopTLVItem(MeshcopTLVType.ACTIVETIMESTAMP, b"\x01")
    dataset = dict(ACTIVE_DATASET)
    if own:
        dataset[MeshcopTLVType.ACTIVETIMESTAMP] = invalid
    with pytest.raises(TLVError):
        pending_dataset(dataset, 1234, [] if own else [invalid])


def test_new_network_dataset() -> None:
    """Test generating the dataset of a new network."""
    dataset = new_network_dataset("ha-thread-1234", 15, 0x1234)

    assert list(dataset) == [
        MeshcopTLVType.ACTIVETIMESTAMP,
        MeshcopTLVType.CHANNEL,
        MeshcopTLVType.CHANNELMASK,
        MeshcopTLVType.EXTPANID,
        MeshcopTLVType.MESHLOCALPREFIX,
        MeshcopTLVType.NETWORKKEY,
        MeshcopTLVType.NETWORKNAME,
        MeshcopTLVType.PANID,
        MeshcopTLVType.PSKC,
        MeshcopTLVType.SECURITYPOLICY,
    ]
    assert dataset[MeshcopTLVType.ACTIVETIMESTAMP].data.hex() == "0000000000010000"
    assert dataset[MeshcopTLVType.CHANNEL].data.hex() == "00000f"
    assert dataset[MeshcopTLVType.CHANNELMASK].data.hex() == "0004001fffe0"
    assert len(dataset[MeshcopTLVType.EXTPANID].data) == 8
    mesh_local_prefix = dataset[MeshcopTLVType.MESHLOCALPREFIX].data
    assert len(mesh_local_prefix) == 8
    assert mesh_local_prefix[0] == 0xFD
    assert len(dataset[MeshcopTLVType.NETWORKKEY].data) == 16
    assert dataset[MeshcopTLVType.NETWORKNAME].data == b"ha-thread-1234"
    assert dataset[MeshcopTLVType.PANID].data.hex() == "1234"
    assert len(dataset[MeshcopTLVType.PSKC].data) == 16
    assert dataset[MeshcopTLVType.SECURITYPOLICY].data.hex() == "02a0f7f8"
    assert parse_tlv(encode_tlv(dataset)) == dataset


def test_new_network_dataset_limits() -> None:
    """Test the longest network name and the lowest PAN ID."""
    dataset = new_network_dataset("ä" * 8, 11, 0)

    assert dataset[MeshcopTLVType.NETWORKNAME].data == ("ä" * 8).encode()
    assert dataset[MeshcopTLVType.PANID].data.hex() == "0000"


def test_new_network_dataset_random_values() -> None:
    """Test two generated datasets share no random value."""
    first = new_network_dataset("OpenThread", 11)
    second = new_network_dataset("OpenThread", 11)

    for tag in (
        MeshcopTLVType.EXTPANID,
        MeshcopTLVType.MESHLOCALPREFIX,
        MeshcopTLVType.NETWORKKEY,
        MeshcopTLVType.PSKC,
    ):
        assert first[tag].data != second[tag].data


def test_new_network_dataset_random_pan_id() -> None:
    """Test the generated PAN ID is never the broadcast PAN ID."""
    with patch(
        "python_otbr_api.tlv_parser.secrets.randbelow", return_value=0xFFFE
    ) as randbelow:
        dataset = new_network_dataset("OpenThread", 26)

    randbelow.assert_called_once_with(0xFFFF)
    assert dataset[MeshcopTLVType.PANID].data.hex() == "fffe"


@pytest.mark.parametrize(
    ("network_name", "channel", "pan_id", "msg"),
    [
        ("", 15, None, "invalid network name ''"),
        ("a" * 17, 15, None, "invalid network name 'aaaaaaaaaaaaaaaaa'"),
        ("ä" * 9, 15, None, "invalid network name 'äääääääää'"),
        ("home\n", 15, None, r"invalid network name 'home\\n'"),
        ("home\x7f", 15, None, r"invalid network name 'home\\x7f'"),
        ("home\ud800", 15, None, r"invalid network name 'home\\ud800'"),
        ("OpenThread", 10, None, "invalid channel '10'"),
        ("OpenThread", 27, None, "invalid channel '27'"),
        ("OpenThread", 15, -1, "invalid PAN ID '-1'"),
        ("OpenThread", 15, 0xFFFF, "invalid PAN ID '65535'"),
    ],
)
def test_new_network_dataset_invalid(
    network_name: str, channel: int, pan_id: int | None, msg: str
) -> None:
    """Test generating a dataset from values a network cannot have."""
    with pytest.raises(TLVError, match=msg):
        new_network_dataset(network_name, channel, pan_id)
