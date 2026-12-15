"""Phone as a remote, through your own Telegram bot.

Only your own chat id is listened to; anyone else gets no answer. From the
phone you can talk to Rose by text, and Allow or Deny her questions with
buttons. Turn it on in Rose's settings and put the bot token in secrets.env.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from ..core.guard import Action
from ..core.skills import Skill

log = logging.getLogger("rose.phone")
API = "https://api.telegram.org/bot{token}/{method}"


class Phone(Skill):
    name = "phone"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.client: httpx.AsyncClient | None = None
        # Texts from the phone run in their own tasks, so the poll loop keeps
        # reading updates (an Allow tap arrives as the next update).
        self._jobs: set[asyncio.Task] = set()

    @property
    def token(self) -> str:
        return self.ctx.settings.secret("TELEGRAM_BOT_TOKEN")

    @property
    def owner_chat(self) -> int:
        try:
            return int(self.ctx.settings.get("phone", "telegram_owner_chat_id"))
        except (TypeError, ValueError):
            return 0

    async def call(self, method: str, **params: Any) -> Any:
        assert self.client is not None
        r = await self.client.post(API.format(token=self.token, method=method), json=params)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("description", "Telegram error"))
        return data["result"]

    async def send(self, text: str, buttons: list[list[dict[str, str]]] | None = None) -> None:
        if not self.owner_chat:
            return
        params: dict[str, Any] = {"chat_id": self.owner_chat, "text": text[:4000]}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": buttons}
        await self.call("sendMessage", **params)

    async def start(self) -> None:
        if not (self.ctx.settings.get("phone", "telegram_enabled") and self.token):
            return
        self.client = httpx.AsyncClient(timeout=40)
        self.ctx.guard.add_approver(self._approver)
        self.ctx.bus.on("notice", self._forward_notice)
        self.task = asyncio.get_running_loop().create_task(self._poll())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
        for job in list(self._jobs):
            job.cancel()
        if self.client:
            await self.client.aclose()

    async def _approver(self, action: Action) -> None:
        await self.send(f"Rose asks: {action.summary}", [[
            {"text": "Allow", "callback_data": f"allow:{action.id}"},
            {"text": "Deny", "callback_data": f"deny:{action.id}"},
        ]])
        return None  # the answer arrives through the button

    async def _forward_notice(self, event) -> None:  # noqa: ANN001
        # Only high-priority notices go to the phone, and only while the
        # laptop's screen is locked or Rose is asleep.
        if event.data.get("priority") == "high" and self.ctx.extras.get("away"):
            try:
                await self.send(str(event.data.get("text", "")))
            except Exception:  # noqa: BLE001
                pass

    async def _poll(self) -> None:
        offset = 0
        while True:
            try:
                updates = await self.call("getUpdates", offset=offset, timeout=30,
                                          allowed_updates=["message", "callback_query"])
                for u in updates:
                    offset = u["update_id"] + 1
                    if "callback_query" in u:
                        await self._handle(u)  # quick: answers a waiting question
                    else:
                        self._spawn(self._handle(u))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("Telegram: %s", exc)
                await asyncio.sleep(10)

    def _spawn(self, coro) -> None:  # noqa: ANN001
        job = asyncio.get_running_loop().create_task(coro)
        self._jobs.add(job)
        job.add_done_callback(self._job_done)

    def _job_done(self, job: asyncio.Task) -> None:
        self._jobs.discard(job)
        if not job.cancelled() and job.exception() is not None:
            log.warning("Phone message failed", exc_info=job.exception())

    async def _handle(self, u: dict[str, Any]) -> None:
        if "callback_query" in u:
            q = u["callback_query"]
            if q.get("from", {}).get("id") != self.owner_chat:
                return
            verb, _, action_id = str(q.get("data", "")).partition(":")
            ok = self.ctx.guard.answer(action_id, verb == "allow")
            await self.call("answerCallbackQuery", callback_query_id=q["id"],
                            text=("Allowed" if verb == "allow" else "Denied") if ok else "That question has closed.")
            return
        msg = u.get("message") or {}
        if msg.get("chat", {}).get("id") != self.owner_chat:
            return  # strangers get nothing
        text = (msg.get("text") or "").strip()
        if not text:
            return
        if text in ("/start", "/help"):
            await self.send("Hi. Text me anything you'd say to Rose. Allow and Deny buttons show up here too.")
            return
        ask = self.ctx.extras.get("ask_text")
        if ask is None:
            await self.send("Rose isn't ready yet.")
            return
        reply = await ask(text, source="phone")
        await self.send(reply or "Done.")
