"""Webcam: off unless you switch it on yourself in Rose's settings window.

There is no voice command, tool or message that can switch it on. When it's
on, Rose takes one picture only when you ask a question about what the
camera sees, shows a red dot while she does, and keeps no picture."""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

from ..core.skills import Skill
from ..core.tools import tool

OFF = "The camera is off. Only you can switch it on, in Rose's settings window."
CAPTURE_TIMEOUT = 15.0


async def _stop(proc: asyncio.subprocess.Process | None) -> None:
    """Kill the capture if it's still running and wait until it has exited."""
    if proc is None or proc.returncode is not None:
        return
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except asyncio.TimeoutError:
        pass


def capture_command(out: Path) -> list[str] | None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return None
    if sys.platform.startswith("win"):
        # The first camera Windows lists; name can be set with ROSE_CAMERA.
        import os

        cam = os.environ.get("ROSE_CAMERA", "")
        if not cam:
            return None
        return [ffmpeg, "-loglevel", "error", "-f", "dshow", "-i", f"video={cam}", "-frames:v", "1", "-y", str(out)]
    return [ffmpeg, "-loglevel", "error", "-f", "v4l2", "-i", "/dev/video0", "-frames:v", "1", "-y", str(out)]


class Webcam(Skill):
    name = "webcam"

    @tool("look_through_camera", "Take one picture with the webcam and answer a question about it. Only works if "
          "the owner has switched the camera on in the settings window.",
          {"question": {"type": "string"}}, ["question"])
    async def look_through_camera(self, question: str) -> str:
        # Read fresh every time, so switching it off in the window wins at once.
        if not self.ctx.settings.get("owner_only", "webcam"):
            return OFF
        if self.ctx.brain is None:
            return "I can't look right now."
        with tempfile.TemporaryDirectory(prefix="rose-cam-") as tmp:
            out = Path(tmp) / "cam.jpg"
            cmd = capture_command(out)
            if cmd is None:
                return "I need ffmpeg (and on Windows, ROSE_CAMERA set to the camera's name) to use the webcam."
            self.ctx.show("camera", "on")
            proc: asyncio.subprocess.Process | None = None
            try:
                proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL,
                                                            stderr=asyncio.subprocess.PIPE)
                try:
                    _, err = await asyncio.wait_for(proc.communicate(), CAPTURE_TIMEOUT)
                except asyncio.TimeoutError:
                    return "The camera took too long, so I switched it off."
            finally:
                # Only say "off" once ffmpeg is really gone (timeout, stop or error).
                await _stop(proc)
                self.ctx.show("camera", "off")
            if proc.returncode != 0 or not out.exists():
                return "The camera didn't give me a picture. " + err.decode(errors="replace")[-200:]
            data = out.read_bytes()
        self.ctx.activity.record("camera", "Took one webcam picture", question=question)
        return await self.ctx.brain.see(
            f"This is a webcam picture. Answer briefly in spoken English. Question: {question}",
            data, "image/jpeg")
