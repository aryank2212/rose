// The Assistant pages of the ROSE window: the ROSE assistant's own window (rose/ui, served by the assistant on
// 127.0.0.1) shown inside this one, so there is one ROSE app. This window's sidebar picks the page and the frame
// hides its own. The frame stays loaded while other pages are shown and is told when it is off screen, so it draws
// nothing then. If ROSE isn't running the page says so, and can start its login service.

import { invoke } from "@tauri-apps/api/core";
import { IS_TAURI } from "../core/bridge";
import { h, clear } from "../views/dom";
import { hero } from "./hero";
import { card, row } from "./ui";

export type RoseView = "today" | "chat" | "activity" | "systems" | "prefs" | "analytics";
export const ROSE_VIEWS: RoseView[] = ["today", "chat", "activity", "systems", "prefs", "analytics"];

/** How often the address is checked while the page is shown: ROSE gets a new one each time it starts. */
const RECHECK_MS = 5000;
/** How long a start may take: the rose folder may be on a drive that mounts late. */
const START_WAIT_MS = 45_000;

async function windowUrl(): Promise<string | null> {
  if (!IS_TAURI) return null;
  try {
    return await invoke<string | null>("rose_window_url");
  } catch {
    return null;
  }
}

export class RoseFrame {
  readonly el = h("div", { class: "hub-rose" });
  private frame: HTMLIFrameElement | null = null;
  private url: string | null = null;
  private view: RoseView = "today";
  private active = false;
  private windowShown = true;
  private timer: number | null = null;
  private starting = false;
  private checking = false;
  /** ROSE's page said hello: the frame shows ROSE, not an error page from a moment it wasn't answering. */
  private alive = false;

  constructor(
    private readonly onView: (view: RoseView) => void,
    private readonly onAttention: (count: number) => void,
  ) {
    this.el.hidden = true;
    window.addEventListener("message", (e) => {
      if (!this.frame || !this.url || e.source !== this.frame.contentWindow) return;
      if (e.origin !== new URL(this.url).origin) return;
      const d = e.data as { type?: string; view?: string; count?: number } | null;
      if (!d || typeof d !== "object") return;
      this.alive = true;
      if (d.type === "rose:view" && ROSE_VIEWS.includes(d.view as RoseView)) {
        this.view = d.view as RoseView;
        this.onView(this.view);
      } else if (d.type === "rose:attention") {
        this.onAttention(Math.max(0, Number(d.count) || 0));
      }
    });
  }

  show(view: RoseView) {
    this.view = view;
    this.active = true;
    this.el.hidden = false;
    this.post({ type: "rose:view", view });
    this.postShown();
    void this.check();
    if (this.timer === null) this.timer = window.setInterval(() => void this.check(), RECHECK_MS);
  }

  hide() {
    this.active = false;
    this.el.hidden = true;
    this.postShown();
    if (this.timer !== null) window.clearInterval(this.timer);
    this.timer = null;
  }

  setWindowShown(shown: boolean) {
    this.windowShown = shown;
    this.postShown();
  }

  private post(msg: object) {
    if (!this.frame?.contentWindow || !this.url) return;
    this.frame.contentWindow.postMessage(msg, new URL(this.url).origin);
  }

  private postShown() {
    this.post({ type: "rose:shown", shown: this.active && this.windowShown });
  }

  /** Loads the frame when ROSE appears or restarts (a new address), or says it isn't running. */
  private async check() {
    if (this.checking) return;
    this.checking = true;
    try {
      const url = await windowUrl();
      if (url && url === this.url && this.frame && this.alive) return;
      if (url) this.load(url);
      else if (this.frame || !this.el.firstChild) this.offline();
    } finally {
      this.checking = false;
    }
  }

  private load(url: string) {
    this.url = url;
    this.alive = false;
    this.starting = false;
    const frame = h("iframe", { title: "ROSE", src: `${url}&embed=1&view=${this.view}` });
    frame.addEventListener("load", () => {
      this.post({ type: "rose:view", view: this.view });
      this.postShown();
    });
    clear(this.el);
    this.el.append(frame);
    this.frame = frame;
  }

  private offline(problem?: string) {
    this.frame = null;
    this.url = null;
    this.onAttention(0);
    const start = h("button", { class: "hub-btn primary", text: this.starting ? "Starting…" : "Start ROSE" });
    start.disabled = this.starting;
    start.addEventListener("click", () => void this.start());
    const page = h(
      "div",
      { class: "hub-page" },
      hero("rose", "ROSE isn't running", "The conversation, its tasks and their approvals show here once it is.", [start]),
      card(
        row("Starts with your session", "ROSE runs as the systemd user service rose, so it is already on after you log in."),
        row("If it doesn't come up", "Its log is ~/.local/state/rose/rose.log; journalctl --user -u rose has the rest."),
      ),
    );
    if (problem) page.append(h("div", { class: "hub-warn", role: "alert", text: problem }));
    clear(this.el);
    this.el.append(h("div", { class: "hub-scroll" }, page));
  }

  private async start() {
    this.starting = true;
    this.offline();
    try {
      await invoke("rose_start");
    } catch (err) {
      this.starting = false;
      this.offline(String(err));
      return;
    }
    const until = Date.now() + START_WAIT_MS;
    while (Date.now() < until && !this.frame) {
      await new Promise((r) => setTimeout(r, 1000));
      const url = await windowUrl();
      if (url) {
        this.load(url);
        return;
      }
    }
    if (!this.frame) {
      this.starting = false;
      this.offline("ROSE didn't come up within 45 seconds. See ~/.local/state/rose/rose.log.");
    }
  }
}
