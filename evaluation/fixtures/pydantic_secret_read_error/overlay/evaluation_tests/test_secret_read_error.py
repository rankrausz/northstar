import pytest

from pydantic_settings import BaseSettings
from pydantic_settings.exceptions import SettingsError
from pydantic_settings.sources import SecretsSettingsSource


class SecretSettings(BaseSettings):
    secret_value: str


def test_invalid_utf8_secret_has_source_context_and_chains_decode_error(tmp_path):
    secret = tmp_path / "secret_value"
    secret.write_bytes(b"\xff\xfe")
    source = SecretsSettingsSource(SecretSettings, secrets_dir=tmp_path)

    with pytest.raises(SettingsError) as caught:
        source()

    assert "secret_value" in str(caught.value)
    assert str(secret.resolve()) in str(caught.value)
    assert isinstance(caught.value.__cause__, UnicodeDecodeError)
