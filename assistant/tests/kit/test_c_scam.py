"""Scam shield: the scorer and the read-only hook on incoming messages."""

from __future__ import annotations

import pytest

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import scam_shield as ss

SCAMS = [
    "Dear customer your SBI account will be blocked today. Update KYC immediately: http://sbi-kyc.xyz/u",
    "Congratulations! You won KBC lottery Rs 25 lakh. Pay processing fee via UPI. Contact on telegram",
    "Hi, I sent you a 6 digit code by mistake, please send me the OTP you received",
    "Your electricity will be disconnected tonight at 9.30 pm. Call the officer immediately",
    "Part time job: like youtube videos and earn 5000 daily. Registration fee Rs 500",
    "Please enter UPI PIN to receive Rs 5000 refund",
    "This is CBI cyber crime branch. Illegal parcel in your name. Install AnyDesk now",
    "Buy Google Play gift cards worth 10000 urgently and send me the codes",
]
SAFE = [
    "Hi, are we meeting at 5?",
    "Your OTP for login is 482913. Do not share it with anyone. - HDFC Bank",
    "Rent is due on the 5th, I'll pay by UPI tonight",
    "Here's the repo: https://github.com/example/project",
    "Can you send me the slides from class?",
]


@pytest.mark.parametrize("text", SCAMS)
def test_scams_score_high(text):
    score, reasons = ss.scam_score(text)
    assert score >= 5, (score, reasons)
    assert reasons


@pytest.mark.parametrize("text", SAFE)
def test_normal_messages_score_low(text):
    score, _ = ss.scam_score(text)
    assert score < 5, score


def test_reasons_are_strongest_first_and_shortener_noticed():
    score, reasons = ss.scam_score("Claim your prize now: bit.ly/3abc")
    assert reasons[0].startswith("it's about a prize")
    assert any("shortened link" in r for r in reasons)


def test_safe_label_trims_outside_names():
    assert ss.safe_label("Bank‮ Support\n\n" + "x" * 80).startswith("Bank Support")
    assert len(ss.safe_label("y" * 200)) == 40
    assert ss.safe_label("") == "someone"


def test_verdict_levels():
    assert ss.verdict(9, ["a", "b"], 5).startswith("That looks like a scam: a and b")
    assert "suspicious" in ss.verdict(3, ["a"], 5)
    assert ss.verdict(0, [], 5).startswith("I don't see scam signs")


async def _shield():
    ctx = Context(settings=Settings.load())
    notices = []

    async def grab(e):
        notices.append((e["text"], e["priority"]))

    ctx.bus.on("notice", grab)
    shield = ss.ScamShield(ctx)
    await shield.start()
    return ctx, shield, notices


async def test_hook_warns_on_scam_and_never_repeats_text():
    ctx, shield, notices = await _shield()
    await ctx.bus.emit("message.received", contact="Unknown 98765", app="whatsapp", handle="9198765@s.whatsapp.net",
                       text=SCAMS[0])
    await ctx.bus.emit("message.received", contact="Riya", app="instagram", handle="1", text="see you at 5")
    assert len(notices) == 1
    text, prio = notices[0]
    assert text.startswith("That message from Unknown 98765 looks like a scam: ") and prio == "high"
    assert "sbi-kyc" not in text  # the message itself isn't read out
    said = await shield.scam_check("the last message")
    assert said.startswith("The last message, from Riya") and "don't see" in said
    said = await shield.scam_check("last message from unknown")
    assert "looks like a scam" in said
    await shield.stop()
    await ctx.bus.emit("message.received", contact="X", app="whatsapp", handle="2", text=SCAMS[1])
    assert len(notices) == 1


async def test_watch_off_and_pasted_text():
    ctx, shield, notices = await _shield()
    ctx.settings.set("scam", "watch", False)
    await ctx.bus.emit("message.received", contact="X", app="whatsapp", handle="2", text=SCAMS[1])
    assert notices == []
    assert "looks like a scam" in await shield.scam_check(SCAMS[5])
    assert "haven't received" in await ss.ScamShield(ctx).scam_check("")


async def test_email_event_is_checked_too():
    ctx, shield, notices = await _shield()
    await ctx.bus.emit("email.received", sender="Prize Dept", subject="You won!",
                       snippet="Claim your prize. Pay the processing fee in bitcoin today only.")
    assert notices and "Prize Dept" in notices[0][0]
