"""Rose Notch: a small pill at the top of the screen.

It shows what Rose is doing (asleep, listening, thinking, speaking, muted),
her last line, drafts, a red dot while the camera is in use, and Allow / Deny
buttons when she asks before doing something risky. It runs Tk in its own
thread so it never slows the voice down. Without a display it quietly turns
itself off and Rose prints to the terminal instead.
"""

from __future__ import annotations

import asyncio
import logging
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
        self.dot = tk.Canvas(self.frame, width=12, height=12, bg="#111111", highlightthickness=0)
        self.dot_id = self.dot.create_oval(2, 2, 11, 11, fill=COLORS["asleep"], outline="")
        self.dot.grid(row=0, column=0, padx=(0, 8))
        self.state = tk.Label(self.frame, text="Rose", fg="white", bg="#111111", font=("Sans", 10, "bold"))
        self.state.grid(row=0, column=1, sticky="w")
        self.cam = tk.Label(self.frame, text="", fg="#ff1744", bg="#111111", font=("Sans", 10, "bold"))
        self.cam.grid(row=0, column=2, padx=6)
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
        root.mainloop()

    def _place(self) -> None:
        self.root.update_idletasks()
        w = max(260, self.frame.winfo_reqwidth())
        x = (self.root.winfo_screenwidth() - w) // 2
        self.root.geometry(f"{w}x{self.frame.winfo_reqheight()}+{x}+8")

    def _drain(self) -> None:
        try:
            while True:
                kind, text = self.q.get_nowait()
                self._apply(kind, text)
        except queue.Empty:
            pass
        self.root.after(50, self._drain)

    def _apply(self, kind: str, text: str) -> None:
        if kind in LABELS:
            self.state.config(text=LABELS[kind])
            self.dot.itemconfig(self.dot_id, fill=COLORS[kind])
            if kind == "asleep":
                self.line.config(text="")
        elif kind in ("rose", "you"):
            self.line.config(text=("You: " if kind == "you" else "") + text[:300], fg="#dddddd")
        elif kind == "draft":
            self.line.config(text=text[:600], fg="#90caf9")
        elif kind == "mode":
            self.line.config(text=text, fg="#a5d6a7")
        elif kind == "camera":
            self.cam.config(text="● camera" if text == "on" else "")
        elif kind == "ask":
            action_id, _, summary = text.partition("\t")
            self.asks.append((action_id, summary))
            self._show_ask()
        elif kind == "ask_closed":
            self.asks = [a for a in self.asks if a[0] != text]
            self._show_ask()
        self._place()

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
