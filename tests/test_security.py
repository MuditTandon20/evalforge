import pytest

from evalforge.security import generate_api_key, parse_prefix, verify_key


def test_generated_key_roundtrip():
    key, prefix, key_hash = generate_api_key()
    assert key.startswith(f"ef_{prefix}_")
    assert parse_prefix(key) == prefix
    assert verify_key(key, key_hash)
    assert not verify_key(key + "x", key_hash)
    assert key not in key_hash  # we never store plaintext


def test_keys_are_unique():
    assert len({generate_api_key()[0] for _ in range(200)}) == 200


@pytest.mark.parametrize("bad", ["", "sk_live_abc", "ef_short_x", "ef_12345678"])
def test_malformed_keys_rejected(bad):
    with pytest.raises(ValueError):
        parse_prefix(bad)
