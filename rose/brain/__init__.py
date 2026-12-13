"""Pick the brain named in settings."""

from __future__ import annotations

from ..core.settings import Settings
from .base import Brain, BrainError, Conversation, Message, RawTurn, TextChunk, ToolCall, system_prompt

__all__ = ["Brain", "BrainError", "Conversation", "Message", "RawTurn", "TextChunk", "ToolCall", "make_brain", "system_prompt"]


def make_brain(settings: Settings) -> Brain:
    provider = settings.get("brain", "provider")
    temperature = float(settings.get("brain", "temperature"))
    if provider == "ollama":
        from .ollama import OllamaBrain

        return OllamaBrain(settings.get("brain", "ollama_model"), settings.get("brain", "ollama_url"), temperature)
    from .gemini import GeminiBrain

    return GeminiBrain(settings.secret("GEMINI_API_KEY"), settings.get("brain", "gemini_model"), temperature)
