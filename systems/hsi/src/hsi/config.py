"""Settings loader — reads config/settings.yaml + .env into a typed dict."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_settings(path: Path | str | None = None) -> dict[str, Any]:
    """Load YAML settings + env vars. Env wins."""
    load_dotenv(PROJECT_ROOT / ".env")

    settings_path = Path(path) if path else (PROJECT_ROOT / "config" / "settings.yaml")
    with open(settings_path) as f:
        cfg = yaml.safe_load(f)

    cfg["env"] = {
        "futu_host": os.getenv("FUTU_OPEND_HOST", "127.0.0.1"),
        "futu_port": int(os.getenv("FUTU_OPEND_PORT", "11111")),
        "futu_trade_pwd": os.getenv("FUTU_TRADE_PWD", ""),
        "futu_env": os.getenv("FUTU_ENVIRONMENT", "SIMULATE").upper(),
        "telegram_token": os.getenv("TELEGRAM_BOT_TOKEN", ""),
        "telegram_chat_id": os.getenv("TELEGRAM_CHAT_ID", ""),
    }

    # Resolve relative paths against project root
    for k, v in list(cfg.get("data", {}).items()):
        if isinstance(v, str) and not Path(v).is_absolute():
            cfg["data"][k] = str(PROJECT_ROOT / v)
    if "log_file" in cfg.get("logging", {}):
        lf = cfg["logging"]["log_file"]
        if not Path(lf).is_absolute():
            cfg["logging"]["log_file"] = str(PROJECT_ROOT / lf)

    return cfg
