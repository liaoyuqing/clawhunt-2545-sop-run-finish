"""配置 fail-closed：必填项缺失即 ConfigError，进程拒绝启动。"""
from __future__ import annotations

import pytest

from app.config import REQUIRED_KEYS, ConfigError, Settings

pytestmark = pytest.mark.notdb


@pytest.mark.parametrize("missing", REQUIRED_KEYS)
def test_missing_required_key_raises_config_error(missing: str) -> None:
    env = {"DATABASE_URL": "postgresql+psycopg://u:p@h:5432/db", "SOP_SIGNING_KEY": "k"}
    env.pop(missing)
    with pytest.raises(ConfigError) as exc:
        Settings.from_env(env)
    assert missing in str(exc.value)


def test_blank_value_is_treated_as_missing() -> None:
    env = {"DATABASE_URL": "   ", "SOP_SIGNING_KEY": "k"}
    with pytest.raises(ConfigError):
        Settings.from_env(env)


def test_valid_env_returns_settings() -> None:
    env = {"DATABASE_URL": "postgresql+psycopg://u:p@h:5432/db", "SOP_SIGNING_KEY": "abc"}
    settings = Settings.from_env(env)
    assert settings.database_url == env["DATABASE_URL"]
    assert settings.sop_signing_key == "abc"


def test_empty_env_raises() -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({})
