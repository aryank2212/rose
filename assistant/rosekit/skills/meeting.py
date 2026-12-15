"""Meeting buddy: records a call (your mic plus the call's sound) only when
you ask and press Allow, transcribes it on this laptop with the English
Whisper model, and gives you a summary, decisions and to-dos.

Before recording starts Rose reminds you to tell the others on the call,
because recording people without telling them isn't okay (and in many
places isn't legal). The whole feature can be switched off by the owner in
the settings window ([owner_only] meeting_notes).

Linux records with ffmpeg from PipeWire or PulseAudio. Windows records with
the soundcard package (pip install soundcard).
"""

from __future__ import annotations

import asyncio
import shutil
import time
import wave
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool
from ..desktop.base import run


class Meeting(Skill):
    name = "meeting"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.folder = data_dir() / "meetings"
        self.proc: asyncio.subprocess.Process | None = None
        self.win_task: asyncio.Task | None = None
        self.win_stop = False
        self.file: Path | None = None
        self.started = 0.0
        self.watch: asyncio.Task | None = None
        self.offered: set[str] = set()

    async def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.watch = self.ctx.task(self._offer_on_calls())

    async def stop(self) -> None:
        if self.watch:
            self.watch.cancel()
        await self._stop_recording()

    @property
    def allowed(self) -> bool:
        return bool(self.ctx.settings.get("owner_only", "meeting_notes"))

    async def _offer_on_calls(self) -> None:
        while True:
            await asyncio.sleep(15)
            if not self.allowed or not self.ctx.settings.get("meeting", "offer_when_call_opens") or self.recording:
                continue
            d = self.ctx.desktop
            try:
                w = await d.active_window() if d else None
            except Exception:  # noqa: BLE001
                continue
            if w is None:
                continue
            hay = f"{w.app} {w.title}".lower()
            hit = next((a for a in self.ctx.settings.get("meeting", "call_apps") if a.lower() in hay), None)
            key = f"{hit}:{w.title}"
            if hit and key not in self.offered:
                self.offered.add(key)
                await self.ctx.notice("Looks like a call. Say take meeting notes if you want me to record and "
                                      "summarise it.", kind="meeting")

    @property
    def recording(self) -> bool:
        return self.proc is not None or (self.win_task is not None and not self.win_task.done())

    @tool("meeting_notes_start", "Record the current call for notes (mic and call audio).", action_kind="record_call",
          summarize=lambda a: "Record this call (your mic and the call's sound) for notes")
    async def meeting_notes_start(self) -> str:
        if not self.allowed:
            return "Meeting notes are switched off in your settings."
        if self.recording:
            return "I'm already recording."
        self.file = self.folder / time.strftime("%Y-%m-%d_%H%M.wav")
        if self.ctx.platform == "windows":
            msg = self._start_windows()
        else:
            msg = await self._start_linux()
        if msg:
            return msg
        self.started = time.time()
        self.ctx.show("mode", "● Recording call")
        return "Recording. Please tell everyone on the call that you're taking notes. Say stop meeting notes when done."

    async def _start_linux(self) -> str:
        if not shutil.which("ffmpeg"):
            return "Recording calls needs ffmpeg installed."
        code, sink, _ = await run("pactl", "get-default-sink")
        monitor = f"{sink.strip()}.monitor" if code == 0 and sink.strip() else "default"
        self.proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-loglevel", "error", "-y", "-f", "pulse", "-i", "default", "-f", "pulse", "-i", monitor,
            "-filter_complex", "amix=inputs=2:duration=longest", "-ac", "1", "-ar", "16000", str(self.file),
            stdin=asyncio.subprocess.PIPE)
        return ""

    def _start_windows(self) -> str:
        try:
            import soundcard  # noqa: PLC0415, F401
        except ImportError:
            return "Recording calls on Windows needs the soundcard package: pip install soundcard"
        self.win_stop = False
        self.win_task = asyncio.get_running_loop().create_task(asyncio.to_thread(self._record_windows))
        return ""

    def _record_windows(self) -> None:
        import numpy as np  # noqa: PLC0415
        import soundcard as sc  # noqa: PLC0415

        mic = sc.default_microphone()
        loop = sc.get_microphone(sc.default_speaker().name, include_loopback=True)
        frames = []
        with mic.recorder(16000, channels=1) as m, loop.recorder(16000, channels=1) as s:
            while not self.win_stop:
                a, b = m.record(numframes=16000), s.record(numframes=16000)
                frames.append(np.clip((a[:, 0] + b[:, 0]) * 0.7, -1, 1))
        data = (np.concatenate(frames) * 32767).astype(np.int16) if frames else np.zeros(0, np.int16)
        with wave.open(str(self.file), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(data.tobytes())

    async def _stop_recording(self) -> None:
        if self.proc is not None:
            try:
                self.proc.stdin.write(b"q")  # ffmpeg stops cleanly on q
                await self.proc.stdin.drain()
                await asyncio.wait_for(self.proc.wait(), 10)
            except Exception:  # noqa: BLE001
                self.proc.terminate()
            self.proc = None
        if self.win_task is not None:
            self.win_stop = True
            try:
                await self.win_task
            except Exception:  # noqa: BLE001
                pass
            self.win_task = None

    @tool("meeting_notes_stop", "Stop recording the call and write the notes.")
    async def meeting_notes_stop(self) -> str:
        if not self.recording:
            return "I'm not recording anything."
        await self._stop_recording()
        self.ctx.show("mode", "")
        minutes = int((time.time() - self.started) // 60)
        await self.ctx.say(f"Stopped after {minutes} minutes. Writing the notes now.")
        return await self.write_notes(self.file)

    async def write_notes(self, wav: Path | None) -> str:
        if wav is None or not wav.exists():
            return "The recording didn't save."
        text = await asyncio.to_thread(self._transcribe, wav)
        notes_path = wav.with_suffix(".md")
        summary = ""
        if self.ctx.brain is not None and text:
            summary = (await self.ctx.brain.complete(
                "These are a call's transcript. Write meeting notes in Markdown: Summary (3 lines), Decisions, "
                "To-dos with who owns each, Open questions. Use only what's in the transcript.\n\n" + text[:60000]))
        notes_path.write_text(f"{summary}\n\n## Transcript\n\n{text}\n", encoding="utf-8")
        self.ctx.show("notes", summary or text[:1500])
        todos = summary.count("- [") + summary.lower().count("\n- ") if summary else 0
        return f"Notes saved as {notes_path.name}. They're on your screen." + (f" About {todos} items." if todos else "")

    def _transcribe(self, wav: Path) -> str:
        from faster_whisper import WhisperModel  # noqa: PLC0415

        from ..voice.stt import english_model  # noqa: PLC0415

        model = WhisperModel(english_model(self.ctx.settings.get("voice", "stt_model")), compute_type="int8")
        segments, _ = model.transcribe(str(wav), language="en", vad_filter=True)
        return "\n".join(f"[{int(s.start // 60):02d}:{int(s.start % 60):02d}] {s.text.strip()}" for s in segments)
