"""The CLOVE bugs, as tests: mute really mutes, "wake up" really talks
again, she answers when called, and messages never interrupt."""

import asyncio

import pytest

from conftest import AUDIO, FakeBrain, FakeSpeech, FakeSTT
from rosekit.brain.base import Conversation
from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.core.state import Mode
from rosekit.voice.loop import VoiceLoop
from rosekit.voice.notices import NoticeBoard


@pytest.fixture
def rig():
    ctx = Context(settings=Settings.load())
    brain = FakeBrain(reply="It's sunny and 24 degrees.")
    ctx.brain = brain
    quick, main, speech = FakeSTT(), FakeSTT(), FakeSpeech()
    conv = Conversation(brain, ctx.tools, "system")
    loop = VoiceLoop(ctx, asyncio.Queue(), quick, main, speech, conv, NoticeBoard(["Mom"]))
    return ctx, brain, quick, main, speech, loop


async def test_wake_word_gets_an_answer(rig):
    ctx, brain, quick, main, speech, loop = rig
    quick.queue = ["Rose."]
    await loop.handle(AUDIO)
    assert speech.said == ["Yes, Aryan?"]
    assert ctx.state.mode is Mode.LISTENING
    main.queue = ["What's the weather?"]
    await loop.handle(AUDIO)
    assert "It's sunny and 24 degrees." in speech.said
    assert ctx.state.mode is Mode.LISTENING  # follow-up window, no wake word needed


async def test_wake_word_with_command_in_one_go(rig):
    ctx, brain, quick, main, speech, loop = rig
    quick.queue = ["Rose what's the weather"]
    main.queue = ["Rose, what's the weather?"]
    await loop.handle(AUDIO)
    assert brain.seen and brain.seen[-1][-1] == "what's the weather?"
    assert "Yes, Aryan?" not in speech.said


async def test_ignores_speech_without_wake_word_while_asleep(rig):
    ctx, brain, quick, main, speech, loop = rig
    quick.queue = ["I was telling my friend about roses"]
    await loop.handle(AUDIO)
    assert speech.said == [] and not brain.seen


async def test_mute_really_mutes_and_wake_up_really_talks(rig):
    ctx, brain, quick, main, speech, loop = rig
    ctx.state.to(Mode.LISTENING, "test")
    main.queue = ["Mute yourself."]
    await loop.handle(AUDIO)
    assert ctx.state.mode is Mode.MUTED
    said_before = list(speech.said)
    # While muted: no answers, no text replies, the brain is never asked.
    quick.queue = ["Rose what time is it", "Rose open WhatsApp"]
    await loop.handle(AUDIO)
    await loop.handle(AUDIO)
    assert speech.said == said_before and not brain.seen and main.calls == 1
    await loop.say("This must not be spoken")
    assert speech.said == said_before
    quick.queue = ["Wake up."]
    await loop.handle(AUDIO)
    assert ctx.state.mode is Mode.LISTENING
    assert speech.said[-1].startswith("I'm back")
    main.queue = ["What's the weather?"]
    await loop.handle(AUDIO)
    assert speech.said[-1] == "It's sunny and 24 degrees."


async def test_hinglish_to_rose_is_refused_politely(rig):
    ctx, brain, quick, main, speech, loop = rig
    ctx.state.to(Mode.LISTENING, "test")
    main.queue = ["Kya haal hai bhai"]
    await loop.handle(AUDIO)
    assert speech.said == ["Sorry, please say that in English."] and not brain.seen


async def test_messages_wait_for_a_pause_and_a_yes(rig):
    ctx, brain, quick, main, speech, loop = rig
    ctx.state.to(Mode.LISTENING, "test")
    await ctx.bus.emit("notice", text="Are you coming?", sender="Mom", app="WhatsApp", kind="message")
    await ctx.bus.emit("notice", text="lol", sender="Dev", app="Instagram", kind="message")
    assert speech.said == []  # never interrupts
    ctx.state.to(Mode.ASLEEP, "test")
    await loop.pause_point()
    assert speech.said == ["2 new messages, including one from Mom. Want them?"]
    main.queue = ["Yes."]
    await loop.handle(AUDIO)
    assert any("Mom" in s for s in speech.said[1:])
    assert not brain.seen


async def test_focus_holds_messages_but_not_reminders(rig):
    ctx, brain, quick, main, speech, loop = rig
    ctx.extras["focus_until"] = 9e18
    await ctx.bus.emit("notice", text="hey", sender="Dev", kind="message")
    await ctx.bus.emit("notice", text="Reminder: stretch", priority="high", kind="reminder")
    assert speech.said == ["Reminder: stretch"]


async def test_allow_by_voice_while_thinking(rig):
    ctx, brain, quick, main, speech, loop = rig
    from rosekit.core.guard import Action

    ctx.state.to(Mode.LISTENING, "test")
    ctx.state.to(Mode.THINKING, "test")
    action = Action("delete", "Delete notes.txt")
    task = asyncio.ensure_future(ctx.guard.approve(action))
    await asyncio.sleep(0)
    loop._asking.add(action.id)  # Rose asked this one out loud (only those take a spoken answer)
    quick.queue = ["Allow."]
    await loop.handle(AUDIO)
    assert await task is True


async def test_dictation_types_and_stops(rig):
    ctx, brain, quick, main, speech, loop = rig
    from conftest import FakeDesktop
    from rosekit.skills.dictation import Dictation

    ctx.desktop = FakeDesktop()
    d = Dictation(ctx)
    await d.start_dictation()
    ctx.state.to(Mode.LISTENING, "test")
    main.queue = ["Hello team comma the build is green full stop", "Thanks stop dictation"]
    await loop.handle(AUDIO)
    await loop.handle(AUDIO)
    assert ctx.desktop.typed == ["Hello team, the build is green. ", "Thanks"]
    assert "dictation" not in ctx.extras and not brain.seen
