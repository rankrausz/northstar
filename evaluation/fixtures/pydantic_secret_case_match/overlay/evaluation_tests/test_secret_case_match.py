from pathlib import Path
from unittest.mock import patch

from pydantic_settings.sources import SecretsSettingsSource


def test_exact_name_wins_before_case_insensitive_fallback(tmp_path):
    fallback = tmp_path / "api_key"
    exact = tmp_path / "API_KEY"
    fallback.write_text("fallback", encoding="utf-8")
    exact.write_text("exact", encoding="utf-8")

    with patch.object(Path, "iterdir", return_value=iter((fallback, exact))):
        found = SecretsSettingsSource.find_case_path(tmp_path, "API_KEY", False)

    assert found == exact


def test_case_insensitive_fallback_is_retained(tmp_path):
    fallback = tmp_path / "api_key"
    fallback.write_text("fallback", encoding="utf-8")

    assert SecretsSettingsSource.find_case_path(tmp_path, "API_KEY", False) == fallback
