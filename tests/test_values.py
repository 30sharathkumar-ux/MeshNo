import pytest

from temporal_graph_memory.values import decode_value, encode_legacy_value, encode_value


@pytest.mark.parametrize(
    ("value_type", "value", "stored"),
    [
        ("string", '3.12 "stable"', '"3.12 \\"stable\\""'),
        ("boolean", "true", "true"),
        ("integer", "-12", "-12"),
        ("number", "3.125", "3.125"),
        ("numeric-range", "1.25..6", '"1.25..6"'),
    ],
)
def test_values_round_trip_as_canonical_json(value_type, value, stored):
    encoded = encode_value(value, value_type)

    assert encoded == stored
    decoded = decode_value(encoded, value_type)
    if value_type in {"string", "numeric-range"}:
        assert decoded == value
    else:
        assert str(decoded).lower() == value


@pytest.mark.parametrize(
    ("value_type", "legacy", "expected"),
    [
        ("string", "3.12", '"3.12"'),
        ("numeric-range", "1..6", '"1..6"'),
        ("boolean", "true", "true"),
        ("integer", "4", "4"),
        ("number", "4.5", "4.5"),
    ],
)
def test_legacy_value_migration_is_canonical(value_type, legacy, expected):
    assert encode_legacy_value(legacy, value_type) == expected


@pytest.mark.parametrize(
    ("value_type", "value"),
    [
        ("boolean", "1"),
        ("integer", "1.2"),
        ("number", "NaN"),
        ("numeric-range", "6..1"),
    ],
)
def test_encoding_rejects_values_that_do_not_match_declared_type(value_type, value):
    with pytest.raises(ValueError):
        encode_value(value, value_type)
