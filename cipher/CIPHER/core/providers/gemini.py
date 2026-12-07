"""Google Gemini implementation of the CIPHER provider interface."""

from __future__ import annotations

import threading
from typing import Any, Callable, Mapping, Sequence

from core.providers.base import AIProvider, ProviderResponse, ProviderToolCall

try:
    from google import genai
    from google.genai import types
except ImportError:  # pragma: no cover - optional in minimal test environments
    genai = None
    types = None


class GeminiProvider(AIProvider):
    """Google Gen AI SDK adapter for Gemini chat and function calling."""

    def create_client(self, api_key: str, timeout_sec: int) -> Any:
        if genai is None:
            raise RuntimeError(
                "The 'google-genai' package is not installed. Run: pip install -r requirements.txt"
            )
        return genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=timeout_sec * 1000),
        )

    def generate_response(
        self,
        client: Any,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        system_instruction: str,
        temperature: float,
        tools: Sequence[Mapping[str, Any]],
        cancel_event: threading.Event,
        on_token: Callable[[str], None],
    ) -> ProviderResponse:
        if types is None:
            raise RuntimeError(
                "The 'google-genai' package is not installed. Run: pip install -r requirements.txt"
            )

        config: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
        }
        if tools:
            config["tools"] = [self._build_tool(tools)]
            config["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(
                disable=True
            )

        stream = client.models.generate_content_stream(
            model=model,
            contents=self._to_gemini_contents(messages),
            config=types.GenerateContentConfig(**config),
        )
        text_parts: list[str] = []
        function_calls: list[ProviderToolCall] = []
        try:
            for chunk in stream:
                if cancel_event.is_set():
                    break
                delta = getattr(chunk, "text", None) or ""
                if delta:
                    text_parts.append(delta)
                    on_token(delta)
                chunk_calls = self._extract_function_calls(chunk)
                if chunk_calls:
                    function_calls = chunk_calls
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                close()

        return ProviderResponse(text="".join(text_parts), tool_calls=function_calls)

    @staticmethod
    def _build_tool(tools: Sequence[Mapping[str, Any]]) -> Any:
        declarations = [
            types.FunctionDeclaration(
                name=tool["name"],
                description=tool.get("description", ""),
                parameters_json_schema=tool.get("parameters", {}),
            )
            for tool in tools
        ]
        return types.Tool(function_declarations=declarations)

    @staticmethod
    def _to_gemini_contents(messages: Sequence[Mapping[str, Any]]) -> list[Any]:
        contents = []
        for message in messages:
            role = message.get("role", "")
            if role == "assistant":
                role = "model"

            parts = []
            if role == "tool":
                parts.append(
                    types.Part.from_function_response(
                        name=message["name"],
                        response={"result": message.get("content", "")},
                    )
                )
            else:
                for call in message.get("tool_calls", []):
                    parts.append(
                        types.Part.from_function_call(
                            name=call["name"],
                            args=call.get("arguments", {}),
                        )
                    )
                content = message.get("content", "")
                if content:
                    parts.append(types.Part.from_text(text=content))

            if parts:
                contents.append(types.Content(role=role, parts=parts))
        return contents

    @staticmethod
    def _extract_function_calls(response: Any) -> list[ProviderToolCall]:
        raw_calls = getattr(response, "function_calls", None)
        if raw_calls is None:
            raw_calls = []
            for candidate in getattr(response, "candidates", None) or []:
                content = getattr(candidate, "content", None)
                for part in getattr(content, "parts", None) or []:
                    call = getattr(part, "function_call", None)
                    if call is not None:
                        raw_calls.append(call)

        calls = []
        for call in raw_calls:
            name = getattr(call, "name", "")
            args = getattr(call, "args", {}) or {}
            if name and isinstance(args, Mapping):
                calls.append(ProviderToolCall(name=name, arguments=dict(args)))
        return calls
