"""Tests for the user-supplied gold map (support/resistance) text parser."""
from gold_intelligence.services.gold_map import gold_zone_payload, parse_gold_map

SAMPLE = """🗺 نقشه گنج – ۲۷ آذر ۱۴۰۵ (جمعه ۱۸ دسامبر)
3940 - 3938 🔵🔴
3918 - 3917
3910 - 3906 🔵🔴
3888 - 3887 🔴
3878 - 3876 🔵🔴
3848 - 3844 🔵

3643 - 3642 🔵🔴
3523 - 3522 🔵
3552 - 3550 🔴
not a level line
"""


def test_parse_gold_map_reads_ranges_markers_and_skips_header():
    zones = parse_gold_map(SAMPLE)
    assert len(zones) == 9
    # Sorted from highest zone down.
    assert [(z.low, z.high) for z in zones[:3]] == [(3938.0, 3940.0), (3917.0, 3918.0), (3906.0, 3910.0)]
    by_low = {(z.low, z.high): z for z in zones}
    both = by_low[(3938.0, 3940.0)]
    assert both.support and both.resistance
    blue = by_low[(3844.0, 3848.0)]
    assert blue.support and not blue.resistance
    red = by_low[(3887.0, 3888.0)]
    assert red.resistance and not red.support
    neutral = by_low[(3917.0, 3918.0)]
    assert not neutral.support and not neutral.resistance


def test_parse_gold_map_normalizes_order_digits_and_duplicates():
    text = """
    ۳۹۴۰ - ۳۹۳۸ 🔵🔴
    3938 - 3940 🔵🔴
    3938-3940
    ----
    """
    zones = parse_gold_map(text)
    # Duplicate ranges with the same markers are dropped once; different markers stay.
    assert [(z.low, z.high) for z in zones] == [(3938.0, 3940.0), (3938.0, 3940.0)]
    assert zones[0].support and zones[0].resistance
    assert not zones[1].support and not zones[1].resistance


def test_parse_gold_map_rejects_empty_and_invalid_text():
    assert parse_gold_map("") == []
    assert parse_gold_map("نقشه گنج ۲۷ آذر\n---\n0 - 10\nabc") == []


def test_gold_zone_payload_labels_and_kinds():
    payload = gold_zone_payload(parse_gold_map(SAMPLE))
    first = payload[0]
    assert first == {"low": 3938.0, "high": 3940.0, "kind": "both", "label": "S/R 3938-3940"}
    kinds = {row["kind"] for row in payload}
    assert {"both", "support", "resistance", "neutral"} <= kinds
