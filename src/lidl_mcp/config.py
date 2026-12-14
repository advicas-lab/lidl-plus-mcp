from functools import lru_cache
import json
import os
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator


class Settings(BaseModel):
    # Obligatorios en cualquier modo
    lidl_refresh_token: str = Field(min_length=1)
    lidl_store_id: str = Field(min_length=1)
    lidl_language: str = "es"
    lidl_country: str = "ES"

    # Persistencia
    storage_backend: Literal["sqlite", "firestore"] = "sqlite"
    sqlite_path: str = "~/.lidl-mcp/lidl.db"
    min_purchases: int = 2
    max_receipt_pages: int = 3

    # Módulos opcionales
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    mcp_bearer_token: str | None = None

    @field_validator(
        "gemini_api_key",
        "telegram_bot_token",
        "telegram_chat_id",
        "mcp_bearer_token",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    def require_gemini_key(self) -> str:
        if not self.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY no está configurada.")
        return self.gemini_api_key

    def require_telegram(self) -> tuple[str, str]:
        if not self.telegram_bot_token or not self.telegram_chat_id:
            raise RuntimeError(
                "TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID son obligatorias para usar Telegram."
            )
        return self.telegram_bot_token, self.telegram_chat_id

    def require_bearer_token(self) -> str:
        if not self.mcp_bearer_token:
            raise RuntimeError("MCP_BEARER_TOKEN no está configurada.")
        return self.mcp_bearer_token


def _load_raw_config() -> dict[str, Any]:
    load_dotenv()
    raw: dict[str, Any] = {}

    # 1. Variables de entorno individuales
    for field_name in Settings.model_fields:
        env_val = os.getenv(field_name.upper())
        if env_val is not None:
            raw[field_name] = env_val

    # 2. JSON unificado desde Secret Manager (APP_CONFIG) tiene prioridad
    app_config_raw = os.getenv("APP_CONFIG")
    if app_config_raw:
        parsed = json.loads(app_config_raw)
        if not isinstance(parsed, dict):
            raise ValueError("APP_CONFIG debe ser un objeto JSON válido.")
        for key, value in parsed.items():
            norm_key = str(key).strip().lower()
            if norm_key in Settings.model_fields:
                raw[norm_key] = value

    # En Cloud Run, usar firestore por defecto si no se especificó backend
    if "storage_backend" not in raw and os.getenv("K_SERVICE"):
        raw["storage_backend"] = "firestore"

    return raw


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.model_validate(_load_raw_config())
