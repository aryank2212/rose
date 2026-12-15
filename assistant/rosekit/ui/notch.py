"""Rose Notch: a small pill at the top of the screen.

Rose's face is a small animated orb: it breathes while she sleeps, pulses
while she listens, circles while she thinks, ripples while she speaks and
goes still and red when she's muted.

It shows what Rose is doing (asleep, listening, thinking, speaking, muted),
her last line, drafts, a red dot while the camera is in use, and Allow / Deny
buttons when she asks before doing something risky. It runs Tk in its own
thread so it never slows the voice down. Without a display it quietly turns
itself off and Rose prints to the terminal instead.
"""

from __future__ import annotations

import asyncio
import logging
import math
import queue
import subprocess
import sys
import threading
from typing import Callable

from ..core.guard import Action

log = logging.getLogger("rose.notch")

COLORS = {
    "asleep": "#3a3a3a", "listening": "#2e7d32", "thinking": "#6a1b9a", "speaking": "#c2185b",
    "muted": "#b71c1c", "rose": "#c2185b", "you": "#1565c0",
}
LABELS = {"asleep": "Rose", "listening": "Listening", "thinking": "Thinking", "speaking": "Speaking",
          "muted": "Muted"}
PANELS = {"chess", "notes", "search", "plan", "github", "plugins", "money", "journal", "clipboard", "space",
          "habits", "calendar", "mail", "snapshot", "review"}
ORB = 26


def orb_shape(state: str, t: float) -> tuple[float, float, int]:
    """Radius scale, ring scale (0 = no ring) and how many orbiting dots, for time t in seconds."""
    if state == "asleep":
        return 0.62 + 0.06 * math.sin(t * 1.3), 0.0, 0
    if state == "listening":
        return 0.78, 0.8 + 0.2 * ((t * 1.6) % 1.0), 0
    if state == "thinking":
        return 0.6, 0.0, 3
    if state == "speaking":
        return 0.7 + 0.12 * abs(math.sin(t * 9.0)) * (0.6 + 0.4 * math.sin(t * 2.3)), 0.0, 0
    if state == "muted":
        return 0.55, 0.0, 0
    return 0.65, 0.0, 0


class Notch:
    def __init__(self, loop: asyncio.AbstractEventLoop, answer: Callable[[str, bool], bool]) -> None:
        self.loop = loop
        self.answer = answer
        self.q: "queue.Queue[tuple[str, str]]" = queue.Queue()
        self.available = False
        self._ready = threading.Event()
        self.thread = threading.Thread(target=self._run, name="rose-notch", daemon=True)

    def start(self, timeout: float = 3.0) -> bool:
        self.thread.start()
        self._ready.wait(timeout)
        return self.available

    # -- called from Rose (any thread) ---------------------------------------
    def show(self, kind: str, text: str) -> None:
        if self.available:
            self.q.put((kind, text))
        elif kind in ("rose", "you", "draft"):
            print(f"[{kind}] {text}", flush=True)

    async def approver(self, action: Action) -> None:
        self.show("ask", f"{action.id}\t{action.summary}")
        return None  # the answer comes from the buttons

    # -- Tk thread -------------------------------------------------------------
    def _run(self) -> None:
        try:
            import tkinter as tk
        except ImportError:
            self._ready.set()
            return
        try:
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 - no display
            log.info("No notch: %s", exc)
            self._ready.set()
            return
        self.available = True
        self.tk = tk
        self.root = root
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.93)
        except tk.TclError:
            pass
        root.configure(bg="#111111")
        self.frame = tk.Frame(root, bg="#111111", padx=14, pady=6)
        self.frame.pack(fill="both", expand=True)
        self.dot = tk.Canvas(self.frame, width=ORB, height=ORB, bg="#111111", highlightthickness=0)
        self.dot_id = self.dot.create_oval(0, 0, 1, 1, fill=COLORS["asleep"], outline="")
        self.ring_id = self.dot.create_oval(0, 0, 1, 1, outline=COLORS["listening"], width=1)
        self.orbit_ids = [self.dot.create_oval(0, 0, 1, 1, fill="#e1bee7", outline="") for _ in range(3)]
        self.slash_id = self.dot.create_line(0, 0, 0, 0, fill="white", width=2)
        self.dot.grid(row=0, column=0, rowspan=1, padx=(0, 8))
        self.face_state = "asleep"
        self.t0 = 0.0
        self.state = tk.Label(self.frame, text="Rose", fg="white", bg="#111111", font=("Sans", 10, "bold"))
        self.state.grid(row=0, column=1, sticky="w")
        self.cam = tk.Label(self.frame, text="", fg="#ff1744", bg="#111111", font=("Sans", 10, "bold"))
        self.cam.grid(row=0, column=2, padx=6)
        self.streak = tk.Label(self.frame, text="", fg="#ffb74d", bg="#111111", font=("Sans", 9))
        self.streak.grid(row=0, column=4, padx=(6, 0))
        self.badge = tk.Label(self.frame, text="", fg="#80deea", bg="#111111", font=("Sans", 9))
        self.badge.grid(row=0, column=5, padx=(6, 0))
        self.gear = tk.Label(self.frame, text="⚙", fg="#bbbbbb", bg="#111111", cursor="hand2")
        self.gear.grid(row=0, column=3, padx=(8, 0))
        self.gear.bind("<Button-1>", lambda _e: open_settings_window())
        self.line = tk.Label(self.frame, text="", fg="#dddddd", bg="#111111", wraplength=420, justify="left",
                             font=("Sans", 10))
        self.line.grid(row=1, column=0, columnspan=4, sticky="w")
        self.ask_frame = tk.Frame(self.frame, bg="#111111")
        self.ask_text = tk.Label(self.ask_frame, text="", fg="#ffd54f", bg="#111111", wraplength=420,
                                 justify="left", font=("Sans", 10))
        self.ask_text.pack(anchor="w")
        buttons = tk.Frame(self.ask_frame, bg="#111111")
        buttons.pack(anchor="e", pady=(4, 0))
        tk.Button(buttons, text="Allow", command=lambda: self._answer(True), bg="#2e7d32", fg="white",
                  relief="flat", padx=10).pack(side="left", padx=4)
        tk.Button(buttons, text="Deny", command=lambda: self._answer(False), bg="#424242", fg="white",
                  relief="flat", padx=10).pack(side="left")
        self.asks: list[tuple[str, str]] = []
        self._place()
        self._ready.set()
        root.after(50, self._drain)
        root.after(40, self._animate)
        root.mainloop()

    def _animate(self) -> None:
        import time as _time

        t = _time.monotonic()
        scale, ring, dots = orb_shape(self.face_state, t)
        c, half = ORB / 2, ORB / 2 - 1
        r = half * scale
        color = COLORS.get(self.face_state, COLORS["asleep"])
        self.dot.coords(self.dot_id, c - r, c - r, c + r, c + r)
        self.dot.itemconfig(self.dot_id, fill=color)
        rr = half * ring
        self.dot.coords(self.ring_id, c - rr, c - rr, c + rr, c + rr)
        self.dot.itemconfig(self.ring_id, state="normal" if ring else "hidden")
        for i, oid in enumerate(self.orbit_ids):
            if i < dots:
                a = t * 4.0 + i * 2 * math.pi / 3
                x, y = c + half * 0.85 * math.cos(a), c + half * 0.85 * math.sin(a)
                self.dot.coords(oid, x - 2, y - 2, x + 2, y + 2)
                self.dot.itemconfig(oid, state="normal")
            else:
                self.dot.itemconfig(oid, state="hidden")
        if self.face_state == "muted":
            self.dot.coords(self.slash_id, c - r * 0.7, c + r * 0.7, c + r * 0.7, c - r * 0.7)
            self.dot.itemconfig(self.slash_id, state="normal")
        else:
            self.dot.itemconfig(self.slash_id, state="hidden")
        self.root.after(40, self._animate)

    def _place(self) -> None:
        self.root.update_idletasks()
        w = max(260, self.frame.winfo_reqwidth())
        x = (self.root.winfo_screenwidth() - w) // 2
        self.root.geometry(f"{w}x{self.frame.winfo_reqheight()}+{x}+8")

    def _drain(self) -> None:
        try:
            while True:
                kind, text = self.q.get_nowait()
                if kind == "__call__":
                    try:
                        text(self.root)  # a skill's window code, run in the Tk thread
                    except Exception:  # noqa: BLE001
                        log.exception("A window job failed")
                    continue
                self._apply(kind, text)
        except queue.Empty:
            pass
        self.root.after(50, self._drain)

    def _apply(self, kind: str, text: str) -> None:
        if kind in LABELS:
            self.state.config(text=LABELS[kind])
            self.face_state = kind
            if kind == "asleep":
                self.line.config(text="")
        elif kind in ("rose", "you"):
            self.line.config(text=("You: " if kind == "you" else "") + text[:300], fg="#dddddd", font=("Sans", 10))
        elif kind == "draft":
            self.line.config(text=text[:600], fg="#90caf9")
        elif kind == "mode":
            self.line.config(text=text, fg="#a5d6a7")
        elif kind == "streak":
            self.streak.config(text=f"🔥 {text}" if text and text != "0" else "")
        elif kind in PANELS:
            mono = kind == "chess"
            self.line.config(text=text[:900], fg="#e0e0e0", font=("DejaVu Sans Mono", 12) if mono else ("Sans", 10))
        elif kind == "camera":
            self.cam.config(text="● camera" if text == "on" else "")
        elif kind == "badge":
            self.badge.config(text=text[:24])
        elif kind in ("alert", "warning"):
            self.line.config(text=text[:600], fg="#ef9a9a", font=("Sans", 10))
        elif kind == "ask":
            action_id, _, summary = text.partition("\t")
            self.asks.append((action_id, summary))
            self._show_ask()
        elif kind == "ask_closed":
            self.asks = [a for a in self.asks if a[0] != text]
            self._show_ask()
        elif text and not kind.startswith("_") and kind not in ("auto-sent", "ocr"):
            # Any other panel a skill shows: plain text on the line.
            self.line.config(text=text[:900], fg="#e0e0e0", font=("Sans", 10))
        self._place()

    def call(self, fn) -> None:  # noqa: ANN001
        """Run fn(root) in the Tk thread. Skills use it for their own windows."""
        self.q.put(("__call__", fn))

    def _show_ask(self) -> None:
        if self.asks:
            self.ask_text.config(text=f"Allow this? {self.asks[0][1]}")
            self.ask_frame.grid(row=2, column=0, columnspan=4, sticky="we", pady=(6, 0))
        else:
            self.ask_frame.grid_forget()

    def _answer(self, allowed: bool) -> None:
        if not self.asks:
            return
        action_id, _ = self.asks.pop(0)
        self.loop.call_soon_threadsafe(self.answer, action_id, allowed)
        self._show_ask()
        self._place()


def open_settings_window() -> None:
    subprocess.Popen([sys.executable, "-m", "rose", "settings"])  # noqa: S603
