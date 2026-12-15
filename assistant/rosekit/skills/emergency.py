"""Emergency phrase: send your location to your emergency contact on Telegram.

Your emergency contact is a Telegram chat id that only you can set, in the
owner-only part of Rose's settings window. Nothing goes out without one yes
from you (the usual Allow card). The location is an approximate one from your
internet connection, or the place you wrote in emergency.fixed_place.

Saying the emergency phrase (default "red alert protocol") asks the same
question, once the voice loop publishes what you said on the bus as
"voice.command" events.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus

import httpx

from ..core.guard import Action
from ..core.skills import Skill
from ..core.tools import tool
from ._owner_ping import ping_owner

log = logging.getLogger("rose.emergency")

IP_LOOKUP = "https://ipapi.co/json/"
TELEGRAM = "https://api.telegram.org/bot{token}/{method}"
NOT_SET = ("Your emergency contact isn't set. Put their Telegram chat id in emergency contact, in the "
           "owner-only section of Rose's settings window.")


@dataclass
class Place:
    label: str
    lat: float | None = None
    lon: float | None = None
    link: str = ""
    approximate: bool = False


# -- pure helpers ------------------------------------------------------------------------------
def maps_link(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.5f},{lon:.5f}"


def parse_coords(text: str) -> tuple[float, float] | None:
    m = re.fullmatch(r"\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*", text or "")
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if -90 <= lat <= 90 and -180 <= lon <= 180:
        return lat, lon
    return None


def place_from_text(text: str) -> Place:
    """The fixed place you set: coordinates get a pin, an address gets a map search."""
    coords = parse_coords(text)
    if coords:
        lat, lon = coords
        return Place(label=f"{lat:.5f}, {lon:.5f}", lat=lat, lon=lon, link=maps_link(lat, lon))
    clean = " ".join((text or "").split())
    return Place(label=clean, link=f"https://www.google.com/maps/search/?api=1&query={quote_plus(clean)}")


def parse_ipapi(data: Any) -> Place | None:
    """ipapi.co JSON -> Place, or None when the lookup failed."""
    if not isinstance(data, dict) or data.get("error"):
        return None
    try:
        lat, lon = float(data["latitude"]), float(data["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    bits = [str(data.get(k) or "").strip() for k in ("city", "region", "country_name")]
    seen: list[str] = []
    for b in bits:
        if b and b not in seen:
            seen.append(b)
    label = "near " + ", ".join(seen) if seen else f"{lat:.4f}, {lon:.4f}"
    return Place(label=label, lat=lat, lon=lon, link=maps_link(lat, lon), approximate=True)


def emergency_text(owner: str, place: Place | None) -> str:
    who = owner.strip() or "The owner of this laptop"
    text = f"EMERGENCY: {who} used their emergency phrase and may need help. Sent by Rose, their assistant."
    if place is None:
        text += " I couldn't find a location."
    else:
        approx = " (approximate, from the internet connection)" if place.approximate else ""
        text += f" Location: {place.label}{approx}."
        if place.link:
            text += f" Map: {place.link}"
    return text


def normalize_phrase(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split())


def phrase_matches(said: str, phrase: str) -> bool:
    p = normalize_phrase(phrase)
    return bool(p) and normalize_phrase(said) == p


class Emergency(Skill):
    name = "emergency"
    description = "Sends your location to your emergency contact after one yes."

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self._off = None
        self._busy = False

    async def start(self) -> None:
        # Fires only once the voice loop publishes your commands (see the module docstring).
        self._off = self.ctx.bus.on("voice.command", self._on_voice)

    async def stop(self) -> None:
        if self._off:
            self._off()
            self._off = None

    async def _on_voice(self, event) -> None:  # noqa: ANN001
        if event.get("guest"):
            return
        phrase = str(self.ctx.settings.get("emergency", "phrase") or "")
        if phrase_matches(str(event.get("text", "")), phrase):
            self.ctx.task(self._from_voice())

    async def _from_voice(self) -> None:
        result = await self.emergency()
        await self.ctx.say(result)

    # -- I/O (kept thin so tests can replace it) --------------------------------------------
    async def _get_json(self, url: str) -> Any:
        async with httpx.AsyncClient(timeout=8) as client:
            r = await client.get(url, headers={"User-Agent": "rose-assistant"})
            return r.json()

    def _host_telegram(self) -> Any:
        """Inside Rose 1.1 the host's own bot can reach the emergency contact (and only that chat)."""
        call = self.ctx.extras.get("rose_telegram")
        ready = getattr(call, "ready", None)
        return call if call is not None and (not callable(ready) or ready()) else None

    async def _telegram(self, method: str, **params: Any) -> Any:
        token = self.ctx.settings.secret("TELEGRAM_BOT_TOKEN")
        if not token and (host := self._host_telegram()) is not None:
            return await host(method, **params)
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                r = await client.post(TELEGRAM.format(token=token, method=method), json=params)
                data = r.json()
        except Exception as exc:  # noqa: BLE001 - the error text could hold the token-bearing URL
            raise RuntimeError(f"couldn't reach Telegram ({type(exc).__name__})") from None
        if not isinstance(data, dict) or not data.get("ok"):
            desc = str(data.get("description", "")) if isinstance(data, dict) else ""
            raise RuntimeError(f"Telegram said: {desc[:120] or 'no'}")
        return data.get("result")

    async def locate(self) -> Place | None:
        fixed = str(self.ctx.settings.get("emergency", "fixed_place") or "").strip()
        if fixed:
            return place_from_text(fixed)
        try:
            return parse_ipapi(await self._get_json(IP_LOOKUP))
        except Exception as exc:  # noqa: BLE001
            log.warning("Location lookup failed: %s", type(exc).__name__)
            return None

    # -- tool -------------------------------------------------------------------------------
    @tool("emergency", "Emergency: after one yes from the owner, send the owner's current location to their "
          "emergency contact on Telegram. Use when the owner says they are in danger or asks for help to be sent.")
    async def emergency(self) -> str:
        contact = str(self.ctx.settings.get("owner_only", "emergency_contact") or "").strip()
        if not contact:
            return NOT_SET
        if not self.ctx.settings.secret("TELEGRAM_BOT_TOKEN") and not self._host_telegram():
            return ("I can't send it: the Telegram bot token isn't set. Add TELEGRAM_BOT_TOKEN to Rose's "
                    "secrets file.")
        if self._busy:
            return "I'm already asking you about sending your location."
        self._busy = True
        try:
            place = await self.locate()
            text = emergency_text(self.ctx.owner, place)
            details = {"to": "your emergency contact", "location": place.label if place else "unknown"}
            sent: dict[str, Any] = {"message": False, "pin": False}

            async def send() -> dict[str, Any]:
                await self._telegram("sendMessage", chat_id=contact, text=text[:4000])
                sent["message"] = True
                if place is not None and place.lat is not None and place.lon is not None:
                    try:
                        await self._telegram("sendLocation", chat_id=contact, latitude=place.lat,
                                             longitude=place.lon)
                        sent["pin"] = True
                    except Exception as exc:  # noqa: BLE001 - the message already went
                        log.warning("Location pin failed: %s", exc)
                return sent

            try:
                ran, _ = await self.ctx.guard.run(
                    Action("send_message", "Send your location to your emergency contact", details), send)
            except Exception as exc:  # noqa: BLE001
                if sent["message"]:
                    ran = True
                else:
                    reason = str(exc).rstrip(".")
                    return (f"Not sent: {reason}. Check that your emergency contact has started a chat with "
                            "your Rose bot.")
            if not ran:
                return "Not sent. I didn't get your yes, so nothing went out."
            where = place.label if place else "no location, since I couldn't find one"
            await ping_owner(self.ctx, f"I sent your location to your emergency contact: {where}.")
            self.ctx.activity.record("emergency", "Sent your location to your emergency contact", location=where)
            if place is None:
                return "Sent. I couldn't find your location, but your emergency contact has the alert."
            return "Sent. Your emergency contact has your location."
        finally:
            self._busy = False
