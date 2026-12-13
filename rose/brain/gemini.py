"""Gemini brain (text in, text out, streamed).

Rose does her own English-only listening and speaking on the laptop, so
Gemini is used only for thinking. That keeps the language boundary in Rose's
hands rather than a cloud voice's.
"""

from __future__ import annotations

from typing import Any, AsyncIterator

from .base import Brain, BrainError, Message, RawTurn, TextChunk, ToolCall, args_to_dict


class GeminiBrain(Brain):
    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash", temperature: float = 0.6) -> None:
        if not api_key:
            raise BrainError("No Gemini key. Put GEMINI_API_KEY in your secrets file.")
        from google import genai  # imported here so Rose starts fast

        self._genai = genai
        self.client = genai.Client(api_key=api_key)
        self.model = model
        self.temperature = temperature

    def _contents(self, history: list[Message]) -> list[Any]:
        from google.genai import types

        contents: list[Any] = []
        for m in history:
            if m.role == "user":
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=m.text)]))
            elif m.role == "assistant":
                if m.raw is not None:
                    contents.append(m.raw)
                    continue
                parts = []
                if m.text:
                    parts.append(types.Part.from_text(text=m.text))
                for c in m.tool_calls:
                    parts.append(types.Part.from_function_call(name=c.name, args=c.args))
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif m.role == "tool":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_function_response(name=m.tool_name, response={"result": m.text})],
                    )
                )
        return contents

    async def stream(
        self, system: str, history: list[Message], tools: list[dict[str, Any]]
    ) -> AsyncIterator[TextChunk | ToolCall | RawTurn]:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system or None,
            temperature=self.temperature,
            tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in tools])] if tools else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True) if tools else None,
        )
        model_parts: list[Any] = []
        try:
            stream = await self.client.aio.models.generate_content_stream(
                model=self.model, contents=self._contents(history), config=config
            )
            async for chunk in stream:
                for cand in chunk.candidates or []:
                    if not cand.content or not cand.content.parts:
                        continue
                    for part in cand.content.parts:
                        model_parts.append(part)
                        if getattr(part, "thought", False):
                            continue
                        if part.function_call:
                            fc = part.function_call
                            yield ToolCall(name=fc.name, args=args_to_dict(fc.args or {}), id=fc.id or fc.name)
                        elif part.text:
                            yield TextChunk(part.text)
        except BrainError:
            raise
        except Exception as exc:  # noqa: BLE001 - turn SDK errors into one readable kind
            raise BrainError(_explain(exc)) from exc
        if model_parts:
            # Per-call: yielded with the turn, never kept on the shared brain object.
            yield RawTurn(types.Content(role="model", parts=model_parts))


    async def see(self, prompt: str, image: bytes, mime: str = "image/png", system: str = "") -> str:
        from google.genai import types

        try:
            resp = await self.client.aio.models.generate_content(
                model=self.model,
                contents=[types.Content(role="user", parts=[
                    types.Part.from_bytes(data=image, mime_type=mime), types.Part.from_text(text=prompt)])],
                config=types.GenerateContentConfig(system_instruction=system or None, temperature=0.3),
            )
        except Exception as exc:  # noqa: BLE001
            raise BrainError(_explain(exc)) from exc
        return (resp.text or "").strip()


def _explain(exc: Exception) -> str:
    text = str(exc)
    low = text.lower()
    if "api key" in low or "permission" in low or "401" in low or "403" in low:
        return "Gemini refused the key. Check GEMINI_API_KEY in your secrets file."
    if "429" in low or "quota" in low or "exhausted" in low:
        return "Gemini's quota is used up for now."
    if "connect" in low or "timeout" in low or "network" in low:
        return "I can't reach Gemini. Check the internet connection."
    return f"Gemini error: {text[:200]}"
