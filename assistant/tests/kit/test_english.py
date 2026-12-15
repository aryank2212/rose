import pytest

from rosekit.core.english import NOT_ENGLISH_NOTICE, ensure_english, is_english


@pytest.mark.parametrize("text", [
    "What's the weather like today?", "Open Firefox and play some music.", "Send Rahul a message saying I'm late.",
    "Hi", "Yes", "Mute yourself", "The sun is out, so let's go for a walk.",
])
def test_english_passes(text):
    assert is_english(text)


@pytest.mark.parametrize("text", [
    "Kya haal hai bhai", "acha theek hai, kal milte hain", "Sure bhai, I'll do it now", "नमस्ते, कैसे हो?",
    "haan", "chal theek hai yaar",
])
def test_hindi_and_hinglish_blocked(text):
    assert not is_english(text)


async def test_ensure_english_translates():
    async def translate(_t):
        return "Okay, see you tomorrow."

    text, changed = await ensure_english("acha theek hai, kal milte hain", translate)
    assert changed and text == "Okay, see you tomorrow."


async def test_ensure_english_never_speaks_hinglish_even_if_translation_fails():
    async def bad(_t):
        return "theek hai bhai"

    text, _ = await ensure_english("acha theek hai, kal milte hain", bad)
    assert text == NOT_ENGLISH_NOTICE
    text, _ = await ensure_english("kya haal hai bhai", None)
    assert text == NOT_ENGLISH_NOTICE
