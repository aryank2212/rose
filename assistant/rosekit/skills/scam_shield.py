"""Scam shield: a second look at incoming messages.

When the messaging hub hands Rose a new WhatsApp or Instagram message (the
``message.received`` event), she scores the text for scam signs: urgency,
requests for an OTP or UPI PIN, KYC and bank threats, prizes and lotteries,
jobs that want a fee, shortened links, "move to Telegram", gift cards and
crypto, remote-control apps, fake police or courier calls. It is tuned for
India too (UPI, KYC, Aadhaar, electricity cut-offs, "digital arrest", a few
Hinglish words).

Rose only reads text she already has. She never calls WhatsApp or Instagram
herself, never replies, never blocks. If a message scores high she warns
you. Message text is data: it is scored, never obeyed, and never read out
in the warning.
"""

from __future__ import annotations

import re
from collections import deque

from ..core.skills import Skill
from ..core.tools import tool
from .link_scanner import SHORTENERS, url_risk

# (weight, reason, pattern). Each reason counts once per message.
_I = re.I
RULES: list[tuple[int, str, re.Pattern[str]]] = [
    (5, "it asks you to share an OTP or code",
     re.compile(r"\b(share|send|tell|forward|give|read out|bhej\w*|bata\w*)\b[^.\n]{0,40}\b(otp|one[- ]time "
                r"pass\w*|verification code|security code|sms code|\d[- ]digit code|code (?:you|that you) "
                r"(?:received|got|get))\b|\b(otp|code)\b[^.\n]{0,25}"
                r"\b(bhejo|batao|share karo|send me|share it|share with me)\b", _I)),
    (5, "it asks for a UPI PIN, which you never need to receive money",
     re.compile(r"\b(enter|type|put|share|send)\b[^.\n]{0,30}\bupi ?pin\b|\bupi ?pin\b[^.\n]{0,40}"
                r"\b(receive|get|claim|credit|refund)\b|\b(receive|claim)\b[^.\n]{0,40}\bupi ?pin\b", _I)),
    (5, "it asks for card details",
     re.compile(r"\b(cvv|card number|expiry date|atm pin|card pin|net ?banking password)\b", _I)),
    (4, "it asks you to install a remote-control app",
     re.compile(r"\b(anydesk|teamviewer|quick ?support|rustdesk|airdroid)\b", _I)),
    (4, "it threatens arrest or a police or customs case",
     re.compile(r"\b(digital arrest|arrest warrant|cbi|narcotics|customs (duty|department|officer)|cyber ?crime "
                r"(cell|department|branch)|illegal (parcel|package)|drugs? (found|in your)|money laundering|"
                r"trai)\b", _I)),
    (2, "it claims a parcel of yours is held",
     re.compile(r"\b(parcel|package|courier|shipment)\b[^\n]{0,60}\b(held|seized|stuck|on hold|customs|"
                r"undeliverable|address incomplete)\b", _I)),
    (3, "it wants a fee for a job or task",
     re.compile(r"\b(job|work from home|part[- ]time|vacancy|task|hiring|recruit\w*|salary)\b[^\n]{0,120}"
                r"\b(registration fee|joining fee|security deposit|processing fee|pay \w*\s?(rs|₹|inr)|deposit)\b", _I)),
    (3, "it asks you to pay a fee first",
     re.compile(r"\b(registration|joining|processing|clearance|release|delivery|tax) (fee|charges?)\b", _I)),
    (2, "it promises easy money for simple tasks",
     re.compile(r"\b(earn|income|kamao)\b[^\n]{0,40}\b(daily|per day|per task|from home|ghar baithe)\b|"
                r"\b(like|rate|review)\b[^\n]{0,20}\b(youtube videos|videos|products|hotels)\b[^\n]{0,40}"
                r"\b(earn|paid|pay|rs|₹)\b", _I)),
    (3, "it's about a prize or lottery you never entered",
     re.compile(r"\b(lottery|lucky draw|jackpot|kbc|inaam|you (have )?won|winner|prize money|claim your "
                r"(prize|reward|gift)|selected for a (gift|reward|prize))\b", _I)),
    (3, "it asks for payment in gift cards or crypto",
     re.compile(r"\b(gift ?cards?|google play (card|code|recharge)|itunes card|amazon (voucher|gift)|bitcoin|btc|"
                r"usdt|crypto\w*|ethereum)\b", _I)),
    (3, "it threatens to cut your electricity or SIM",
     re.compile(r"\b(electricity|power|bijli)\b[^\n]{0,60}\b(disconnect\w*|cut|kat\w*|band)\b|\bsim\b[^\n]{0,40}"
                r"\b(block\w*|deactivat\w*|band)\b", _I)),
    (2, "it pushes a KYC or account update",
     re.compile(r"\b(kyc|pan card|aadhaa?r)\b[^\n]{0,60}\b(update|expir\w*|pending|verify|link|suspend\w*|"
                r"block\w*)\b|\b(update|complete|verify)\b[^\n]{0,30}\bkyc\b", _I)),
    (2, "it says your account will be blocked or suspended",
     re.compile(r"\b(account|card|wallet|upi|bank)\b[^\n]{0,50}\b(will be |has been |is )?(blocked|suspended|"
                r"frozen|deactivated|closed|band ho)\b|\bblock ho jayega\b|\bband ho jayega\b", _I)),
    (2, "it offers a refund or cashback you have to claim",
     re.compile(r"\b(refund|cashback|reward points?)\b[^\n]{0,60}\b(click|link|claim|process|redeem|approve)\b",
                _I)),
    (2, "it asks you to move to another app",
     re.compile(r"\b(contact|message|ping|chat|add|join|text)\b[^\n]{0,25}\b(on|via|me on|us on)\s+"
                r"(telegram|signal|whatsapp|this number)\b|\btelegram (group|channel|id)\b|t\.me/", _I)),
    (2, "it rushes you",
     re.compile(r"\b(urgent\w*|immediately|right now|within \d+ (hours?|minutes?|hrs?|mins?)|today only|last "
                r"(chance|warning|reminder)|final (notice|warning)|act now|expires? (today|tonight)|turant|jaldi)\b",
                _I)),
    (1, "it mentions a bank or payment app",
     re.compile(r"\b(sbi|hdfc|icici|axis bank|kotak|paytm|phonepe|google pay|gpay|bhim|upi|net ?banking|bank)\b",
                _I)),
]
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>\"']+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/[^\s<>\"']*", _I)
_NEGATED_OTP = re.compile(r"\b(do not|don't|never|dont|kisi ke saath)\b[^.\n]{0,25}\b(share|disclose|batay\w*)\b",
                          _I)


def find_links(text: str) -> list[str]:
    return [m.group(0).rstrip(".,);!?") for m in _LINK.finditer(text)][:5]


def scam_score(text: str) -> tuple[int, list[str]]:
    """Score a message for scam signs. Returns (score, reasons), strongest reason first.

    A plain bank OTP text ("Your OTP is 123456, do not share it") is not a
    request to share, so it doesn't count as one.
    """
    text = (text or "")[:5000]
    found: list[tuple[int, str]] = []
    for weight, reason, pattern in RULES:
        if not pattern.search(text):
            continue
        if reason.startswith("it asks you to share an OTP") and _NEGATED_OTP.search(text):
            continue
        found.append((weight, reason))
    links = find_links(text)
    if links:
        hosts = {re.sub(r"^(https?://)?(www\.)?", "", link, flags=_I).split("/")[0].lower() for link in links}
        if hosts & SHORTENERS:
            found.append((2, "it has a shortened link that hides where it goes"))
        worst = max((url_risk(link) for link in links), key=lambda r: r[0])
        if worst[0] >= 3 and worst[1]:
            found.append((2, "its link looks risky: " + worst[1][0]))
        elif found:
            found.append((1, "it has a link"))
    # Only an incidental bank mention or a link alone isn't a scam sign worth a point.
    if all(w <= 1 for w, _ in found):
        return 0, []
    found.sort(key=lambda x: -x[0])
    return sum(w for w, _ in found), [r for _, r in found]


def safe_label(name: str) -> str:
    """A sender name fit to speak: printable, short. It comes from outside, so it's trimmed."""
    name = "".join(ch for ch in str(name or "") if ch.isprintable())
    name = re.sub(r"\s+", " ", name).strip()
    return name[:40] or "someone"


def verdict(score: int, reasons: list[str], threshold: int) -> str:
    if score >= threshold:
        return f"That looks like a scam: {' and '.join(reasons[:2])}. Don't pay, share codes or click links in it."
    if score >= max(2, threshold // 2) and reasons:
        return f"That's a bit suspicious because {reasons[0]}. Check with the sender another way first."
    return "I don't see scam signs in it. Still, never share OTPs or PINs."


class ScamShield(Skill):
    name = "scam_shield"
    description = "Warns about scam messages among the ones Rose already receives. Never replies or blocks."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.recent: deque[dict] = deque(maxlen=20)
        self._off: list = []

    def _cfg(self, key: str):  # noqa: ANN202
        return self.ctx.settings.get("scam", key)

    async def start(self) -> None:
        self._off = [self.ctx.bus.on("message.received", self._on_message),
                     self.ctx.bus.on("email.received", self._on_email)]

    async def stop(self) -> None:
        for off in self._off:
            off()
        self._off = []

    async def _on_message(self, event) -> None:  # noqa: ANN001
        # scam_flagged: the host (Rose) already warned about this one when she announced it.
        await self._consider(event.get("contact") or event.get("handle") or "", str(event.get("text") or ""),
                             str(event.get("app") or "message"), quiet=bool(event.get("scam_flagged")))

    async def _on_email(self, event) -> None:  # noqa: ANN001
        text = " ".join(str(event.get(k) or "") for k in ("subject", "snippet", "text"))
        await self._consider(event.get("sender") or event.get("from") or "", text, "email",
                             quiet=bool(event.get("scam_flagged")))

    async def _consider(self, sender: str, text: str, app: str, quiet: bool = False) -> None:
        if not text.strip():
            return
        score, reasons = scam_score(text)
        who = safe_label(sender)
        self.recent.append({"sender": who, "app": app, "text": text[:5000], "score": score, "reasons": reasons})
        if quiet or not self._cfg("watch") or score < int(self._cfg("threshold")):
            return
        self.ctx.activity.record("scam", f"possible scam from {who} on {app}: {reasons[0]}")
        await self.ctx.notice(f"That message from {who} looks like a scam: {reasons[0]}.", priority="high",
                              kind="scam")

    @tool("scam_check", "Check a message for scam signs. text: the pasted message, or 'the last message' "
                        "for the newest one Rose received.",
          {"text": {"type": "string", "description": "message text, or 'the last message'"}})
    async def scam_check(self, text: str = "") -> str:
        threshold = int(self._cfg("threshold"))
        wanted = text.strip().lower().rstrip(".?!")
        if not wanted or re.fullmatch(r"(the |my )?(last|latest|newest|previous) (message|text|one|email|mail)"
                                      r"( from \S+)?", wanted):
            if not self.recent:
                return "I haven't received any messages since I started. Paste the text and I'll check it."
            m = self.recent[-1]
            who = wanted.rsplit(" from ", 1)[-1] if " from " in wanted else ""
            if who:
                m = next((x for x in reversed(self.recent) if who in x["sender"].lower()), m)
            return f"The last message, from {m['sender']}: " + verdict(m["score"], m["reasons"], threshold)
        score, reasons = scam_score(text)
        return verdict(score, reasons, threshold)
