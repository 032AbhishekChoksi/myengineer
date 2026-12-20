"""Google Gemini provider adapter using the official google-genai SDK."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.llm.base import LLMProvider
from app.llm.retry import classify_http_status
from app.llm.tool_utils import build_tool_call, extract_tool_choice_name
from app.llm.types import (
    ChatMessage,
    LLMError,
    LLMProviderError,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    StreamChunk,
    TokenUsage,
    ToolCall,
    ToolCallDelta,
    ToolCallPart,
    ToolResultMessage,
)


class GeminiProvider(LLMProvider):
    """Adapter for Google Gemini via google-genai."""

    def __init__(self, *, api_key: str | None = None) -> None:
        self.name = "gemini"
        self._api_key = api_key or ""

    def _client(self) -> genai.Client:
        return genai.Client(api_key=self._api_key)

    def _map_error(self, exc: Exception, model: str) -> LLMError:
        if isinstance(exc, genai_errors.APIError):
            status_code = int(getattr(exc, "code", 502) or 502)
            return classify_http_status(
                status_code,
                str(exc),
                provider=self.name,
                model=model,
            )
        return LLMProviderError(str(exc), provider=self.name, model=model, retryable=True)

    def _build_contents_and_config(
        self, req: LLMRequest
    ) -> tuple[list[genai_types.Content], genai_types.GenerateContentConfig]:
        system_parts: list[str] = []
        contents: list[genai_types.Content] = []
        call_id_to_name: dict[str, str] = {}

        for msg in req.messages:
            if isinstance(msg, ToolResultMessage):
                fn_name = call_id_to_name.get(msg.tool_call_id, "tool")
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[
                            genai_types.Part.from_function_response(
                                name=fn_name,
                                response={"result": msg.content, "is_error": msg.is_error},
                            )
                        ],
                    )
                )
                continue

            assert isinstance(msg, ChatMessage)
            if msg.role == "system":
                system_parts.append(msg.text_content())
                continue

            if msg.role == "tool":
                parts: list[genai_types.Part] = []
                for res in msg.tool_results():
                    fn_name = call_id_to_name.get(res.tool_call_id, "tool")
                    parts.append(
                        genai_types.Part.from_function_response(
                            name=fn_name,
                            response={"result": res.content, "is_error": res.is_error},
                        )
                    )
                if parts:
                    contents.append(genai_types.Content(role="user", parts=parts))
                continue

            if msg.role == "assistant" and not isinstance(msg.content, str):
                model_parts: list[genai_types.Part] = []
                text = msg.text_content()
                if text:
                    model_parts.append(genai_types.Part.from_text(text=text))
                for p in msg.content:
                    if isinstance(p, ToolCallPart):
                        call_id_to_name[p.id] = p.name
                        model_parts.append(
                            genai_types.Part.from_function_call(name=p.name, args=p.arguments)
                        )
                if model_parts:
                    contents.append(genai_types.Content(role="model", parts=model_parts))
                continue

            role = "model" if msg.role == "assistant" else "user"
            contents.append(
                genai_types.Content(
                    role=role,
                    parts=[genai_types.Part.from_text(text=msg.text_content())],
                )
            )

        config_kwargs: dict[str, Any] = {
            "temperature": req.temperature,
        }
        if system_parts:
            config_kwargs["system_instruction"] = "\n\n".join(system_parts)
        if req.max_tokens is not None:
            config_kwargs["max_output_tokens"] = req.max_tokens
        if req.stop:
            config_kwargs["stop_sequences"] = req.stop
        if req.response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = req.response_schema
        if req.tools:
            config_kwargs["tools"] = [
                genai_types.Tool(
                    function_declarations=[
                        genai_types.FunctionDeclaration(
                            name=t.name,
                            description=t.description,
                            parameters_json_schema=t.parameters_json_schema,
                        )
                        for t in req.tools
                    ]
                )
            ]
            if req.tool_choice is not None:
                choice_name = extract_tool_choice_name(req.tool_choice)
                if choice_name:
                    fc_cfg = genai_types.FunctionCallingConfig(
                        mode="ANY",
                        allowed_function_names=[choice_name],
                    )
                elif req.tool_choice == "required":
                    fc_cfg = genai_types.FunctionCallingConfig(mode="ANY")
                elif req.tool_choice == "none":
                    fc_cfg = genai_types.FunctionCallingConfig(mode="NONE")
                else:
                    fc_cfg = genai_types.FunctionCallingConfig(mode="AUTO")
                config_kwargs["tool_config"] = genai_types.ToolConfig(
                    function_calling_config=fc_cfg
                )

        return contents, genai_types.GenerateContentConfig(**config_kwargs)

    @staticmethod
    def _extract_function_calls(resp: Any, start_idx: int = 0) -> list[ToolCall]:
        calls: list[ToolCall] = []
        fn_calls = getattr(resp, "function_calls", None) or []
        for idx, fc in enumerate(fn_calls):
            name = str(getattr(fc, "name", ""))
            args = getattr(fc, "args", None)
            call_id = str(getattr(fc, "id", "") or f"gemini_call_{start_idx + idx}")
            calls.append(
                build_tool_call(
                    call_id=call_id,
                    name=name,
                    raw_arguments=dict(args) if isinstance(args, dict) else args,
                )
            )
        return calls

    async def complete(self, req: LLMRequest) -> LLMResponse:
        """Execute a non-streaming Gemini generate_content call."""
        started = time.perf_counter()
        client = self._client()
        contents, config = self._build_contents_and_config(req)
        try:
            resp = await client.aio.models.generate_content(
                model=req.model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

        tool_calls = self._extract_function_calls(resp)
        meta = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
        latency_ms = int((time.perf_counter() - started) * 1000)

        return LLMResponse(
            text=resp.text or "",
            model=req.model,
            provider=self.name,
            usage=TokenUsage(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total=in_tok + out_tok,
            ),
            tool_calls=tool_calls,
            finish_reason="tool_calls" if tool_calls else "stop",
            latency_ms=latency_ms,
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamChunk]:
        """Stream Gemini generate_content_stream deltas including function calls."""
        client = self._client()
        contents, config = self._build_contents_and_config(req)
        try:
            stream_resp = await client.aio.models.generate_content_stream(
                model=req.model,
                contents=contents,
                config=config,
            )
            last_usage: TokenUsage | None = None
            collected_calls: list[ToolCall] = []
            async for chunk in stream_resp:
                delta = chunk.text or ""
                chunk_calls = self._extract_function_calls(chunk, start_idx=len(collected_calls))
                tc_deltas: list[ToolCallDelta] = []
                for tc in chunk_calls:
                    idx = len(collected_calls)
                    collected_calls.append(tc)
                    tc_deltas.append(
                        ToolCallDelta(
                            index=idx,
                            id=tc.id,
                            name=tc.name,
                            arguments_delta=json.dumps(tc.arguments),
                        )
                    )
                meta = getattr(chunk, "usage_metadata", None)
                if meta is not None:
                    in_tok = int(getattr(meta, "prompt_token_count", 0) or 0)
                    out_tok = int(getattr(meta, "candidates_token_count", 0) or 0)
                    if in_tok or out_tok:
                        last_usage = TokenUsage(
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            total=in_tok + out_tok,
                        )
                if delta or tc_deltas:
                    yield StreamChunk(delta=delta, tool_call_deltas=tc_deltas)

            yield StreamChunk(
                delta="",
                tool_calls=collected_calls,
                finish_reason="tool_calls" if collected_calls else "stop",
                usage=last_usage,
            )
        except Exception as exc:
            raise self._map_error(exc, req.model) from exc

    async def list_models(self) -> list[ModelInfo]:
        """List available Gemini models."""
        client = self._client()
        try:
            pager = await client.aio.models.list()
            items: list[ModelInfo] = []
            async for m in pager:
                name = str(getattr(m, "name", "")).removeprefix("models/")
                if not name:
                    continue
                items.append(
                    ModelInfo(
                        id=f"gemini/{name}",
                        provider="gemini",
                        model_name=name,
                        display_name=str(getattr(m, "display_name", name) or name),
                        context_window=1000000,
                        available=True,
                    )
                )
            return items
        except Exception as exc:
            raise self._map_error(exc, "") from exc

    async def health_check(self) -> bool:
        """Verify Gemini API key by listing models."""
        try:
            models = await self.list_models()
            return len(models) > 0
        except Exception:
            return False
