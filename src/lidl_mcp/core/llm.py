from dataclasses import dataclass
import json
import logging
import re
from typing import Any, Callable, TypeVar

import httpx
from pydantic import BaseModel

from lidl_mcp.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]


def _extract_json_text(raw: str) -> str:
    """Limpia bloques Markdown ```json ... ``` y extrae el objeto JSON principal."""
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _openai_chat_request(
    cfg: dict[str, str],
    payload: dict[str, Any],
    timeout: float = 90.0,
) -> dict[str, Any]:
    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
    }
    resp = httpx.post(url, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        raise RuntimeError(
            f"Error HTTP {resp.status_code} desde {url}: {resp.text[:400]}"
        )
    return resp.json()


def generate_structured_json(
    prompt: str,
    schema: type[T],
    system_instruction: str | None = None,
    temperature: float = 0.1,
) -> T | None:
    """Genera una respuesta estructurada validada con Pydantic usando el LLM configurado."""
    cfg = get_settings().resolve_llm_config()
    if cfg is None:
        return None

    if cfg["provider"] == "gemini":
        try:
            from google import genai
            from google.genai import types
        except ImportError:
            logger.warning(
                'google-genai no instalado (pip install ".[ai]"); degradando sin cruce semántico.'
            )
            return None

        client = genai.Client(api_key=cfg["api_key"])
        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "response_mime_type": "application/json",
            "response_schema": schema,
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction

        response = client.models.generate_content(
            model=cfg["model"],
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        return schema.model_validate_json(_extract_json_text(response.text or "{}"))

    # Proveedores compatibles con OpenAI (OpenAI, Ollama, OpenRouter, Groq, LM Studio)
    schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    sys_msg = (
        f"{system_instruction}\n\n" if system_instruction else ""
    ) + (
        "Respond ONLY with a valid JSON object matching this JSON Schema (no markdown, no extra text):\n"
        f"{schema_json}"
    )

    payload: dict[str, Any] = {
        "model": cfg["model"],
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": prompt},
        ],
        "response_format": {"type": "json_object"},
    }

    try:
        data = _openai_chat_request(cfg, payload)
    except RuntimeError as exc:
        # Algunos servidores locales rechazan response_format; reintentamos sin él
        if "400" in str(exc):
            payload.pop("response_format", None)
            data = _openai_chat_request(cfg, payload)
        else:
            raise

    content = (
        ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "{}"
    )
    return schema.model_validate_json(_extract_json_text(content))


def chat_with_tools(
    user_text: str,
    system_instruction: str,
    tools: list[ToolSpec],
    temperature: float = 0.2,
    max_rounds: int = 6,
) -> str:
    """Ejecuta una conversación con function calling sobre Gemini o API compatible con OpenAI."""
    cfg = get_settings().require_llm_config()

    if cfg["provider"] == "gemini":
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise RuntimeError(
                'El proveedor Gemini requiere instalar google-genai: pip install ".[ai]"'
            ) from exc

        client = genai.Client(api_key=cfg["api_key"])
        response = client.models.generate_content(
            model=cfg["model"],
            contents=user_text,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=temperature,
                tools=[t.handler for t in tools],
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    maximum_remote_calls=max_rounds
                ),
            ),
        )
        return (
            response.text or "No he podido generar una respuesta. Inténtalo de nuevo."
        ).strip()

    # Bucle de tool calling estándar para OpenAI / Ollama / OpenRouter
    tool_map = {t.name: t for t in tools}
    openai_tools = [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools
    ]

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_instruction},
        {"role": "user", "content": user_text},
    ]

    for _ in range(max_rounds):
        data = _openai_chat_request(
            cfg,
            {
                "model": cfg["model"],
                "temperature": temperature,
                "messages": messages,
                "tools": openai_tools,
                "tool_choice": "auto",
            },
        )
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            return (
                str(msg.get("content") or "").strip()
                or "No he podido generar una respuesta. Inténtalo de nuevo."
            )

        messages.append(
            {
                "role": "assistant",
                "content": msg.get("content") or "",
                "tool_calls": tool_calls,
            }
        )

        for idx, tc in enumerate(tool_calls):
            tc_id = str(tc.get("id") or f"call_{idx}")
            func = tc.get("function") or {}
            fn_name = str(func.get("name") or "")
            raw_args = func.get("arguments") or "{}"

            spec = tool_map.get(fn_name)
            if spec is None:
                result: Any = {"error": f"Unknown tool: {fn_name}"}
            else:
                try:
                    parsed_args = (
                        json.loads(raw_args)
                        if isinstance(raw_args, str)
                        else dict(raw_args)
                    )
                    if not isinstance(parsed_args, dict):
                        parsed_args = {}
                    result = spec.handler(**parsed_args)
                except Exception as exc:
                    result = {"error": f"{type(exc).__name__}: {exc}"}

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    # Última llamada sin herramientas para forzar respuesta final
    final_data = _openai_chat_request(
        cfg,
        {
            "model": cfg["model"],
            "temperature": temperature,
            "messages": messages,
        },
    )
    final_msg = (final_data.get("choices") or [{}])[0].get("message") or {}
    return (
        str(final_msg.get("content") or "").strip()
        or "No he podido generar una respuesta. Inténtalo de nuevo."
    )
