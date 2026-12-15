"""Rose's settings window: the one place owner-only switches can change.

It runs as its own small program (``rose settings``), started by you from the
notch or a terminal. Nothing Rose hears, reads or is told can open it or press
its buttons for you. When you press Save it writes settings.toml, and the
running Rose picks the change up within two seconds.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from ..core import paths
from ..core.settings import OWNER_ONLY_SECTION, SCHEMA, SECRET_NAMES, OwnerPass, Settings, SettingsError, \
    load_secrets

OWNER_HELP = {
    "auto_texter": "Auto-texter: Rose may reply on her own to the people listed below. Off by default.",
    "auto_texter_contacts": "People the auto-texter may answer (names or numbers, comma separated).",
    "webcam": "Webcam: Rose may take a picture when you ask about what the camera sees.",
    "reply_style": "Reply style: like_me (your own words, English or Hinglish per person) or plain English.",
}


def parse_value(kind, text: str):  # noqa: ANN001, ANN201
    kinds = kind if isinstance(kind, tuple) else (kind,)
    if list in kinds:
        return [x.strip() for x in text.split(",") if x.strip()]
    if (int in kinds or float in kinds) and str not in kinds:
        try:
            return int(text) if int in kinds and text.strip().lstrip("-").isdigit() else float(text)
        except ValueError:
            raise SettingsError(f"{text!r} isn't a number.") from None
    if str in kinds and int in kinds and text.strip().isdigit():
        return int(text)
    return text


def show_value(value) -> str:  # noqa: ANN001
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def save_secrets(values: dict[str, str], path: Path | None = None) -> Path:
    path = path or paths.secrets_file()
    keep = load_secrets(path)
    keep.update({k: v for k, v in values.items() if v})
    lines = ["# Rose secrets. Never share or commit this file."]
    lines += [f"{name}={keep.get(name, '')}" for name in SECRET_NAMES]
    lines += [f"{k}={v}" for k, v in keep.items() if k not in SECRET_NAMES]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not paths.IS_WINDOWS:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


def main() -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk

    paths.ensure_dirs()
    settings = Settings.load()
    owner = OwnerPass("settings-window")

    root = tk.Tk()
    root.title("Rose settings")
    root.geometry("720x640")
    tabs = ttk.Notebook(root)
    tabs.pack(fill="both", expand=True, padx=8, pady=8)
    fields: dict[tuple[str, str], tuple[object, object]] = {}

    def page(title: str) -> tk.Frame:
        outer = tk.Frame(tabs)
        canvas = tk.Canvas(outer, highlightthickness=0)
        bar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        tabs.add(outer, text=title)
        return inner

    # Owner-only switches get their own first tab.
    mine = page("Only you")
    tk.Label(mine, text="These switches change only here. Rose cannot change them by voice, by a message,\n"
                        "or because the AI asked.", fg="#b71c1c", justify="left").grid(row=0, column=0,
                                                                                       columnspan=2, sticky="w",
                                                                                       pady=(4, 10))
    sections = [OWNER_ONLY_SECTION] + [s for s in SCHEMA if s != OWNER_ONLY_SECTION]
    for section in sections:
        frame = mine if section == OWNER_ONLY_SECTION else page(section.replace("_", " ").capitalize())
        row = 1 if section == OWNER_ONLY_SECTION else 0
        for key, (kind, _default, help_text) in SCHEMA[section].items():
            value = settings.get(section, key)
            label = OWNER_HELP.get(key, help_text) if section == OWNER_ONLY_SECTION else f"{key}: {help_text}"
            if kind is bool:
                var = tk.BooleanVar(value=value)
                tk.Checkbutton(frame, text=label, variable=var, wraplength=620, justify="left").grid(
                    row=row, column=0, columnspan=2, sticky="w", pady=3)
            else:
                tk.Label(frame, text=label, wraplength=620, justify="left").grid(row=row, column=0, columnspan=2,
                                                                                 sticky="w", pady=(6, 0))
                row += 1
                var = tk.StringVar(value=show_value(value))
                tk.Entry(frame, textvariable=var, width=70).grid(row=row, column=0, columnspan=2, sticky="w")
            fields[(section, key)] = (kind, var)
            row += 1

    keys = page("Keys")
    tk.Label(keys, text="Keys are saved in secrets.env, readable only by you. Leave a box empty to keep the\n"
                        "saved value.", justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=6)
    saved = load_secrets(paths.secrets_file())
    secret_vars: dict[str, tk.StringVar] = {}
    for i, name in enumerate(SECRET_NAMES, start=1):
        status = "saved" if saved.get(name) else "not set"
        tk.Label(keys, text=f"{name} ({status})").grid(row=i, column=0, sticky="w")
        var = tk.StringVar()
        tk.Entry(keys, textvariable=var, show="•", width=48).grid(row=i, column=1, sticky="w", pady=2)
        secret_vars[name] = var

    def save() -> None:
        try:
            for (section, key), (kind, var) in fields.items():
                value = var.get() if kind is bool else parse_value(kind, var.get())  # type: ignore[union-attr]
                settings.set(section, key, value, owner=owner)
            settings.save()
            save_secrets({k: v.get().strip() for k, v in secret_vars.items()})
        except SettingsError as exc:
            messagebox.showerror("Rose settings", str(exc))
            return
        messagebox.showinfo("Rose settings", "Saved. Rose uses the new settings within two seconds.")

    bar = tk.Frame(root)
    bar.pack(fill="x", padx=8, pady=(0, 8))
    tk.Button(bar, text="Save", command=save, width=12).pack(side="right")
    tk.Button(bar, text="Close", command=root.destroy, width=12).pack(side="right", padx=6)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
