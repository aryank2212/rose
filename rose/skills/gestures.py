"""Gesture control through the webcam. It runs only while you have switched
on both the webcam and gestures in Rose's settings window; no voice command
or tool can switch it on. The red camera dot shows the whole time it runs,
and frames are looked at in memory and never saved.

Gestures:
  open palm, held     play or pause music
  victory sign        next track
  thumbs up           "yes" to an offer Rose just made (like reading a message)
  fist, held          stop Rose talking

A thumbs-up never approves anything that needs your Allow (sending,
deleting, paying, running risky commands). Those still need the Allow
button or your voice.

Needs opencv-python and mediapipe (pip install opencv-python mediapipe).
"""

from __future__ import annotations

import asyncio
import os
import threading
import time

from ..core.skills import Skill
from ..core.tools import tool

TIPS = (8, 12, 16, 20)
PIPS = (6, 10, 14, 18)


def classify(landmarks: list[tuple[float, float]]) -> str:
    """Name a hand pose from 21 (x, y) landmarks, y growing downwards."""
    if len(landmarks) < 21:
        return ""
    up = [landmarks[t][1] < landmarks[p][1] for t, p in zip(TIPS, PIPS)]
    thumb_tip, thumb_ip, wrist = landmarks[4], landmarks[3], landmarks[0]
    thumb_up = thumb_tip[1] < thumb_ip[1] < wrist[1] and thumb_tip[1] < min(landmarks[t][1] for t in PIPS)
    if all(up):
        return "palm"
    if up[0] and up[1] and not up[2] and not up[3]:
        return "victory"
    if not any(up):
        return "thumbs_up" if thumb_up else "fist"
    return ""


class Gestures(Skill):
    name = "gestures"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None
        self.stop_flag = threading.Event()
        self.running = False
        self.last_fire: dict[str, float] = {}

    @property
    def allowed(self) -> bool:
        s = self.ctx.settings
        return bool(s.get("owner_only", "webcam")) and bool(s.get("owner_only", "gestures"))

    async def start(self) -> None:
        self.task = self.ctx.task(self._supervise())

    async def stop(self) -> None:
        self.stop_flag.set()
        if self.task:
            self.task.cancel()

    async def _supervise(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            if self.allowed and not self.running:
                self.stop_flag.clear()
                self.running = True
                self.ctx.show("camera", "on")
                try:
                    await asyncio.to_thread(self._watch, loop)
                except Exception as exc:  # noqa: BLE001
                    await self.ctx.notice(f"Gestures stopped: {exc}", kind="system")
                    await asyncio.sleep(60)
                finally:
                    self.running = False
                    self.ctx.show("camera", "off")
            await asyncio.sleep(3)

    def _watch(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            import cv2  # noqa: PLC0415
            import mediapipe as mp  # noqa: PLC0415
        except ImportError as exc:
            raise RuntimeError("install opencv-python and mediapipe") from exc
        cam = cv2.VideoCapture(int(os.environ.get("ROSE_CAMERA_INDEX", "0")))
        hands = mp.solutions.hands.Hands(max_num_hands=1, min_detection_confidence=0.7)
        held, since = "", 0.0
        try:
            while not self.stop_flag.is_set() and self.allowed:
                ok, frame = cam.read()
                if not ok:
                    time.sleep(0.5)
                    continue
                res = hands.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                pose = ""
                if res.multi_hand_landmarks:
                    pts = [(p.x, p.y) for p in res.multi_hand_landmarks[0].landmark]
                    pose = classify(pts)
                if pose != held:
                    held, since = pose, time.time()
                elif pose and time.time() - since > 0.6:
                    asyncio.run_coroutine_threadsafe(self.fire(pose), loop)
                    held, since = "", time.time() + 1.5
                time.sleep(0.08)
        finally:
            cam.release()
            hands.close()

    async def fire(self, pose: str) -> None:
        if time.time() - self.last_fire.get(pose, 0) < 2:
            return
        self.last_fire[pose] = time.time()
        d = self.ctx.desktop
        if pose == "palm" and d:
            await d.media("play_pause")
        elif pose == "victory" and d:
            await d.media("next")
        elif pose == "fist":
            await self.ctx.bus.emit("stop", source="gesture")
        elif pose == "thumbs_up":
            # Only answers Rose's own offers; the guard ignores gestures.
            await self.ctx.bus.emit("offer.answer", source="gesture", yes=True)

    @tool("gestures_status", "Whether gesture control is running.")
    async def gestures_status(self) -> str:
        if not self.allowed:
            return "Gestures are off. Only you can switch them on, with the webcam, in the settings window."
        return "Gestures are on: palm plays or pauses, victory skips, thumbs up says yes to my offers, fist stops me."
