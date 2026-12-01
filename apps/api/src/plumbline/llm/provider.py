"""LLM provider interface, deterministic mock provider, and Google Gemini adapter (step 29)."""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

import httpx

from plumbline.llm.claims import StructuredAnswer, parse_structured_answer

MessageRole = Literal["system", "user", "assistant", "tool"]

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class LLMProviderError(RuntimeError):
    """Raised when an upstream LLM provider call fails or is misconfigured."""


@dataclass(frozen=True, slots=True)
class Message:
    """One turn in a model conversation."""

    role: MessageRole
    content: str
    tool_name: str | None = None
    tool_call_id: str | None = None


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """JSON-schema tool declaration exposed to tool-using LLM providers."""

    name: str
    description: str
    parameters_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCallRequest:
    """One tool invocation requested by an LLM."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Normalized response returned by any ``LLMProvider`` implementation."""

    content: str | None
    tool_calls: tuple[ToolCallRequest, ...] = ()
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw_response: dict[str, Any] | None = None


@runtime_checkable
class LLMProvider(Protocol):
    """Uniform interface for deterministic mock and real LLM providers."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    def generate(
        self,
        messages: Sequence[Message],
        *,
        tools: Sequence[ToolDefinition] = (),
        json_mode: bool = False,
        temperature: float = 0.0,
    ) -> LLMResponse: ...


@dataclass(frozen=True, slots=True)
class RecordedCall:
    """One recorded invocation on ``MockLLMProvider`` for test assertions."""

    messages: tuple[Message, ...]
    tools: tuple[ToolDefinition, ...]
    json_mode: bool
    temperature: float


class MockLLMProvider:
    """Deterministic offline provider for unit tests (scripted queue or callback)."""

    def __init__(
        self,
        responses: Sequence[LLMResponse | str] = (),
        *,
        handler: Callable[[Sequence[Message], Sequence[ToolDefinition], bool], LLMResponse]
        | None = None,
        model_name: str = "mock-llm-v1",
    ) -> None:
        self._queue: list[LLMResponse] = [
            r if isinstance(r, LLMResponse) else LLMResponse(content=r, model=model_name)
            for r in responses
        ]
        self._handler = handler
        self._model_name = model_name
        self.calls: list[RecordedCall] = []

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate(
        self,
        messages: Sequence[Message],
        *,
        tools: Sequence[ToolDefinition] = (),
        json_mode: bool = False,
        temperature: float = 0.0,
    ) -> LLMResponse:
        self.calls.append(
            RecordedCall(
                messages=tuple(messages),
                tools=tuple(tools),
                json_mode=json_mode,
                temperature=temperature,
            )
        )
        if self._handler is not None:
            return self._handler(messages, tools, json_mode)
        if not self._queue:
            raise LLMProviderError("MockLLMProvider has no more scripted responses.")
        return self._queue.pop(0)


class GeminiLLMProvider:
    """Free-tier Google Gemini provider over REST (``gemini-3.8-flash`` via AI Studio).

    Uses ``httpx`` directly with the API key sent in the ``x-goog-api-key`` header (never
    embedded in URLs or logs). Supports both strict JSON mode and native function calling.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        resolved_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")
        if not resolved_key.strip():
            raise LLMProviderError(
                "GEMINI_API_KEY is not set. Provide api_key or set the GEMINI_API_KEY env var."
            )
        resolved_model = (
            model if model is not None else os.environ.get("GEMINI_MODEL", "")
        ).strip() or DEFAULT_GEMINI_MODEL
        self._api_key = resolved_key.strip()
        self._model = resolved_model
        self._timeout = timeout_seconds
        self._client = client

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    def _build_payload(
        self,
        messages: Sequence[Message],
        *,
        tools: Sequence[ToolDefinition],
        json_mode: bool,
        temperature: float,
    ) -> dict[str, Any]:
        system_parts: list[dict[str, str]] = []
        contents: list[dict[str, Any]] = []

        for msg in messages:
            if msg.role == "system":
                system_parts.append({"text": msg.content})
            elif msg.role == "user":
                contents.append({"role": "user", "parts": [{"text": msg.content}]})
            elif msg.role == "assistant":
                contents.append({"role": "model", "parts": [{"text": msg.content}]})
            elif msg.role == "tool":
                tool_name = msg.tool_name or "tool"
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": tool_name,
                                    "response": {"result": msg.content},
                                }
                            }
                        ],
                    }
                )

        gen_config: dict[str, Any] = {"temperature": temperature}
        if json_mode and not tools:
            gen_config["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_config,
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.parameters_schema,
                        }
                        for t in tools
                    ]
                }
            ]
        return payload

    def generate(
        self,
        messages: Sequence[Message],
        *,
        tools: Sequence[ToolDefinition] = (),
        json_mode: bool = False,
        temperature: float = 0.0,
    ) -> LLMResponse:
        url = f"{_GEMINI_API_BASE}/{self._model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        payload = self._build_payload(
            messages,
            tools=tools,
            json_mode=json_mode,
            temperature=temperature,
        )

        owns_client = self._client is None
        client = self._client if self._client is not None else httpx.Client(timeout=self._timeout)
        try:
            resp = client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise LLMProviderError(f"Gemini request failed: {exc}") from exc
        finally:
            if owns_client:
                client.close()

        if resp.status_code >= 400:
            raise LLMProviderError(f"Gemini API error (HTTP {resp.status_code}): {resp.text[:300]}")

        data: dict[str, Any] = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMProviderError("Gemini API returned no candidates.")

        parts = candidates[0].get("content", {}).get("parts") or []
        text_chunks: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for idx, part in enumerate(parts):
            if "text" in part and isinstance(part["text"], str):
                text_chunks.append(part["text"])
            if "functionCall" in part and isinstance(part["functionCall"], dict):
                fc = part["functionCall"]
                args = fc.get("args")
                tool_calls.append(
                    ToolCallRequest(
                        id=f"call_{idx}",
                        name=str(fc.get("name", "")),
                        arguments=args if isinstance(args, dict) else {},
                    )
                )

        usage = data.get("usageMetadata") or {}
        content = "\n".join(text_chunks) if text_chunks else None
        return LLMResponse(
            content=content,
            tool_calls=tuple(tool_calls),
            model=self._model,
            prompt_tokens=int(usage.get("promptTokenCount", 0)),
            completion_tokens=int(usage.get("candidatesTokenCount", 0)),
            raw_response=data,
        )


def generate_structured_answer(
    provider: LLMProvider,
    messages: Sequence[Message],
    *,
    temperature: float = 0.0,
) -> tuple[StructuredAnswer, LLMResponse]:
    """Call ``provider`` in JSON mode and strictly validate its ``StructuredAnswer`` output."""
    response = provider.generate(messages, json_mode=True, temperature=temperature)
    answer = parse_structured_answer(response.content)
    return answer, response
