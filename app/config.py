"""运行期配置：全部必填、无默认值，缺失即 fail-closed。

约定（来自统一技术约定与本单交付口径）：
  * 配置与密钥只从环境变量读取；
  * 配置项必填且没有默认值，缺失或空白时抛 ConfigError，进程拒绝启动；
  * 仓库里只保留 .env.example 模板，不落 .env 实体文件。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

#: 必填环境变量清单（顺序即报错顺序）。
REQUIRED_KEYS: tuple[str, ...] = ("DATABASE_URL", "SOP_SIGNING_KEY")


class ConfigError(RuntimeError):
    """配置缺失或非法。进程必须拒绝启动，不得以任何默认值兜底。"""


@dataclass(frozen=True)
class Settings:
    """已校验的运行期配置。"""

    database_url: str
    sop_signing_key: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        """从环境变量读取配置；任一必填项缺失或空白即抛 ConfigError。"""
        source: Mapping[str, str] = os.environ if env is None else env
        values: dict[str, str] = {}
        missing: list[str] = []
        for key in REQUIRED_KEYS:
            raw = source.get(key)
            if raw is None or not str(raw).strip():
                missing.append(key)
            else:
                values[key] = str(raw).strip()
        if missing:
            raise ConfigError(
                "缺少必填环境变量: "
                + ", ".join(missing)
                + "（配置项无默认值，缺失即拒绝启动）"
            )
        return cls(
            database_url=values["DATABASE_URL"],
            sop_signing_key=values["SOP_SIGNING_KEY"],
        )
