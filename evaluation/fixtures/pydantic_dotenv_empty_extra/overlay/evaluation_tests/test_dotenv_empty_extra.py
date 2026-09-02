from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic_settings.sources import DotEnvSettingsSource


class AllowExtraSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="allow")


def test_explicit_empty_extra_is_preserved_unless_empty_values_are_ignored(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("EVALUATION_EMPTY_EXTRA=\n", encoding="utf-8")

    included = DotEnvSettingsSource(
        AllowExtraSettings,
        env_file=dotenv,
        env_ignore_empty=False,
    )()
    ignored = DotEnvSettingsSource(
        AllowExtraSettings,
        env_file=dotenv,
        env_ignore_empty=True,
    )()

    assert included == {"evaluation_empty_extra": ""}
    assert ignored == {}
