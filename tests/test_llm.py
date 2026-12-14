import json
from typing import Any

import httpx

from lidl_mcp.config import get_settings
from lidl_mcp.core.llm import ToolSpec, chat_with_tools
from lidl_mcp.core.matcher import match_offers


def _reset_llm_env(monkeypatch) -> None:
    monkeypatch.setenv("LIDL_REFRESH_TOKEN", "dummy-token")
    monkeypatch.setenv("LIDL_STORE_ID", "ES0000")
    for var in (
        "APP_CONFIG",
        "LLM_PROVIDER",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
    ):
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()


class _FakeResponse:
    def __init__(self, payload: dict[str, Any], status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self) -> dict[str, Any]:
        return self._payload


def test_resolve_llm_config_providers(monkeypatch) -> None:
    # 1. Sin claves -> None
    _reset_llm_env(monkeypatch)
    assert get_settings().resolve_llm_config() is None

    # 2. Solo GEMINI_API_KEY -> auto selecciona gemini (retrocompatible con Cloud Run)
    _reset_llm_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem-key")
    cfg = get_settings().resolve_llm_config()
    assert cfg is not None
    assert cfg["provider"] == "gemini"
    assert cfg["model"] == "gemini-3.5-flash-lite"

    # 3. Ollama local sin API key
    _reset_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    cfg = get_settings().resolve_llm_config()
    assert cfg is not None
    assert cfg["provider"] == "openai"
    assert cfg["base_url"] == "http://localhost:11434/v1"
    assert cfg["model"] == "qwen2.5:7b"

    # 4. OpenRouter / OpenAI compatible personalizado
    _reset_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-or-test")
    monkeypatch.setenv("LLM_BASE_URL", "https://openrouter.ai/api/v1/")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-4o-mini")
    cfg = get_settings().resolve_llm_config()
    assert cfg is not None
    assert cfg["provider"] == "openai"
    assert cfg["base_url"] == "https://openrouter.ai/api/v1"
    assert cfg["model"] == "openai/gpt-4o-mini"

    get_settings.cache_clear()


def test_matcher_with_ollama_openai_compatible(monkeypatch) -> None:
    _reset_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5:7b")

    captured: dict[str, Any] = {}

    def fake_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: float):
        captured["url"] = url
        captured["model"] = json["model"]
        content = (
            "```json\n"
            '{"matches": [{"offer_id": "c-pasta", "source": "cupon", '
            '"habitual_ticket_name": "PASTA", "offer_title": "Pasta tiburón", '
            '"usual_price": 0.75, "offer_price": "-15%", '
            '"estimated_savings": "-15%", "valid_until": "2026-12-20", '
            '"confidence": "media", "reason": "Variedad estándar de pasta"}]}\n'
            "```"
        )
        return _FakeResponse({"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx, "post", fake_post)

    habituales = [{"art_id": "5706571", "name": "PASTA", "count": 5, "last_price": 0.75}]
    coupons = [
        {
            "id": "c-pasta",
            "title": "Pasta tiburón",
            "brand": "Combino",
            "discount": "-15%",
            "valid_until": "2026-12-20",
        }
    ]

    matches = match_offers(habituales, offers=[], coupons=coupons)
    assert captured["url"] == "http://localhost:11434/v1/chat/completions"
    assert captured["model"] == "qwen2.5:7b"
    assert len(matches) == 1
    assert matches[0]["offer_id"] == "c-pasta"
    assert matches[0]["source"] == "cupon"

    get_settings.cache_clear()


def test_chat_with_tools_openai_loop(monkeypatch) -> None:
    _reset_llm_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")

    calls = {"n": 0}

    def fake_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: float):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "consultar_resumen_gasto",
                                            "arguments": '{"year_month": "2026-12"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            )
        # Segunda vuelta: el modelo recibe el resultado de la tool y contesta
        tool_msg = json["messages"][-1]
        assert tool_msg["role"] == "tool"
        assert "48.5" in tool_msg["content"]
        return _FakeResponse(
            {
                "choices": [
                    {
                        "message": {
                            "content": "En **2026-12** llevas gastados **48,50 €** en Lidl."
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(httpx, "post", fake_post)

    tools = [
        ToolSpec(
            name="consultar_resumen_gasto",
            description="Resumen de gasto mensual",
            parameters={
                "type": "object",
                "properties": {"year_month": {"type": "string"}},
            },
            handler=lambda year_month=None: {
                "period": year_month,
                "total_spent": 48.5,
            },
        )
    ]

    answer = chat_with_tools(
        user_text="¿Cuánto llevo gastado en diciembre?",
        system_instruction="Asistente Lidl",
        tools=tools,
    )
    assert calls["n"] == 2
    assert "48,50 €" in answer

    get_settings.cache_clear()
