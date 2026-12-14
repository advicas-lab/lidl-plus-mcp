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

    # Módulos opcionales: LLM agnóstico (Gemini, OpenAI, Ollama, OpenRouter, etc.)
    llm_provider: Literal["auto", "gemini", "openai", "ollama"] = "auto"
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"

    # Módulos opcionales: Telegram y autenticación HTTP
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    mcp_bearer_token: str | None = None

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: Any) -> str:
        if value is None:
            return "auto"
        text = str(value).strip().lower()
        return text or "auto"

    @field_validator(
        "llm_api_key",
        "llm_base_url",
        "llm_model",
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

    def resolve_llm_config(self) -> dict[str, str] | None:
        """Resuelve el proveedor LLM activo o devuelve None si no hay ninguno configurado."""
        provider = self.llm_provider
        if provider == "auto":
            if self.llm_api_key or self.llm_base_url:
                provider = "openai"
            elif self.gemini_api_key:
                provider = "gemini"
            else:
                return None

        if provider == "gemini":
            api_key = self.gemini_api_key or self.llm_api_key
            if not api_key:
                return None
            return {
                "provider": "gemini",
                "api_key": api_key,
                "model": self.llm_model or self.gemini_model,
                "base_url": "",
            }

        if provider == "ollama":
            base_url = (self.llm_base_url or "http://localhost:11434/v1").rstrip("/")
            return {
                "provider": "openai",
                "api_key": self.llm_api_key or "ollama",
                "model": self.llm_model or "qwen2.5:7b",
                "base_url": base_url,
            }

        # provider == "openai" (OpenAI, OpenRouter, Groq, LM Studio, vLLM, etc.)
        base_url = (self.llm_base_url or "https://api.openai.com/v1").rstrip("/")
        if base_url == "https://api.openai.com/v1" and not self.llm_api_key:
            return None
        return {
            "provider": "openai",
            "api_key": self.llm_api_key or "local-no-key",
            "model": self.llm_model or "gpt-4o-mini",
            "base_url": base_url,
        }

    def require_llm_config(self) -> dict[str, str]:
        cfg = self.resolve_llm_config()
        if cfg is None:
            raise RuntimeError(
                "No hay ningún proveedor LLM configurado. Define GEMINI_API_KEY, "
                "LLM_PROVIDER=ollama o LLM_PROVIDER=openai junto con LLM_API_KEY."
            )
        return cfg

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
