// Rose Notch, Orange: the notch window. It draws what model.ts picks and reports what you press.
//
// Caption speaks (a sentence under a soft orange glow), the Frame asks for urgent things on the whole
// screen edge (its own window, see src/frame), the Label tag shows a timer, and listening is one small line.

import { Bridge, IS_TAURI, onEvent } from "../core/bridge";
import { Sound } from "../core/sound";
import {
  applyHook, applyPush, clock, expire, frameFor, newState, pickView, timerLeft,
  type Effects, type FrameTone, type HookPayload, type NotchState, type Push, type View,
} from "./model";

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c] as string));
const cut = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

const EQ = `<span class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>`;

/** The colour the glow takes: amber needs a yes, green is a call, grey is offline, orange otherwise. */
function glowTone(v: View): string {
  if (v.kind === "approval") return "warn";
  if (v.kind === "call") return "ok";
  if (v.kind === "offline") return "off";
  return "live";
}

export class Orange {
  readonly state: NotchState = newState();
  private stage: HTMLElement;
  private lastKey = "";
  private lastTone: FrameTone | null = null;
  private paused = false;
  private leave: number | null = null;
  private rectKey = "";

  constructor(private root: HTMLElement) {
    root.classList.add("orange");
    root.innerHTML = `<div class="stage" role="status" aria-live="polite" aria-label="Rose Notch"></div>`;
    this.stage = root.querySelector(".stage") as HTMLElement;
    this.stage.addEventListener("click", (e) => this.onClick(e));
    this.stage.addEventListener("pointerover", (e) => {
      if ((e.target as HTMLElement).closest(".hit, .cap.k-summary .body")) this.setHover(true);
    });
    this.stage.addEventListener("pointerleave", () => this.scheduleLeave());
    document.addEventListener("keydown", (e) => this.onKey(e));
  }

  async start() {
    // The window stays at full size: the notch is a glow and a hover strip, never hidden.
    void Bridge.setCollapsed(false);
    void Bridge.roseMute("status").then((m) => {
      if (typeof m === "boolean") {
        this.state.muted = m;
        this.draw();
      }
    });
    await onEvent<HookPayload>("hook", (p) => this.onHook(p));
    await onEvent<Push>("live-push", (p) => this.fx(applyPush(this.state, p, Date.now())));
    await onEvent<{ event: string; number: string; name: string; device: string }>("live-call", (c) => {
      const op: Push = { op: "call", name: c.name || c.number, app: "Phone", state: c.event === "ring" || c.event === "incoming" ? "incoming" : c.event === "end" || c.event === "ended" ? "ended" : "call" };
      this.fx(applyPush(this.state, op, Date.now()));
    });
    await onEvent<boolean>("pointer-inside", (inside) => (inside ? this.setHover(true, false) : this.setHover(false)));
    await onEvent<null>("focus-elsewhere", () => this.setHover(false));
    await onEvent<string>("tray", (what) => this.onTray(what));
    await onEvent<null>("screen-changed", async () => {
      await Bridge.fitZoom(window.devicePixelRatio || 1);
      void Bridge.reposition();
      this.lastKey = "";
      this.draw();
    });
    window.setInterval(() => this.tick(), 1000);
    this.draw();
  }

  // ── Events in ───────────────────────────────────────────────────────────────

  private onHook(p: HookPayload) {
    if (this.paused) {
      // Silence must never cost an agent its answer: hand the request back at once.
      if (p.request_id) void Bridge.approvalDecline(p.request_id);
      return;
    }
    this.fx(applyHook(this.state, p, Date.now()));
  }

  private fx(fx: Effects) {
    if (fx.ack) void Bridge.approvalAck(fx.ack);
    for (const id of fx.decline ?? []) void Bridge.approvalDecline(id);
    if (fx.sound) Sound.play(fx.sound);
    this.draw();
  }

  private onTray(what: string) {
    if (what === "pause") {
      this.paused = !this.paused;
      void Bridge.setPaused(this.paused);
      this.draw();
    } else {
      // Settings, recap, update: all of them live in the ROSE window now.
      this.paused = false;
      void Bridge.setPaused(false);
      void Bridge.openSettingsWindow();
      this.draw();
    }
  }

  private tick() {
    const now = Date.now();
    if (expire(this.state, now)) {
      this.draw();
      return;
    }
    // The clock and the timer tag count without redrawing the whole notch.
    const v = pickView(this.state, now);
    const tm = this.stage.querySelector<HTMLElement>("[data-live-time]");
    if (tm && v.kind === "timer") tm.textContent = clock(timerLeft(v.timer, now));
    if (v.kind === "summary") {
      const t = this.stage.querySelector<HTMLElement>("[data-clock]");
      if (t) t.textContent = hhmm(new Date());
    }
    if (v.kind === "peek" && v.peek.until - now < 600) this.draw();
  }

  // ── Pointer ────────────────────────────────────────────────────────────────

  private setHover(on: boolean, clearLeave = true) {
    if (clearLeave && this.leave != null) {
      window.clearTimeout(this.leave);
      this.leave = null;
    }
    if (this.state.hover === on) return;
    this.state.hover = on;
    this.draw();
  }

  private scheduleLeave() {
    if (this.leave != null) window.clearTimeout(this.leave);
    this.leave = window.setTimeout(() => {
      this.leave = null;
      this.setHover(false);
    }, 260);
  }

  // ── Actions ────────────────────────────────────────────────────────────────

  private onKey(e: KeyboardEvent) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const v = pickView(this.state, Date.now());
    if (v.kind === "approval") {
      const k = e.key.toLowerCase();
      if (k === "y") this.decide(v.approval.requestId, "allow");
      else if (k === "n") this.decide(v.approval.requestId, "deny");
    }
    if (e.key === "Escape" && this.state.peek) {
      this.state.peek = null;
      this.draw();
    }
  }

  private decide(requestId: string, how: "allow" | "deny") {
    const a = this.state.approvals.find((x) => x.requestId === requestId);
    if (!a) return;
    this.state.approvals = this.state.approvals.filter((x) => x.requestId !== requestId);
    if (requestId) void Bridge.approvalDecision(requestId, how);
    Sound.play(how === "allow" ? "approve" : "close");
    this.state.peek = { id: `dec-${Date.now()}`, kind: "done", title: how === "allow" ? "Allowed" : "Denied", sub: cut(a.title, 70), until: Date.now() + 2600 };
    this.draw();
  }

  private onClick(e: MouseEvent) {
    const el = (e.target as HTMLElement).closest<HTMLElement>("[data-act]");
    if (!el) return;
    const id = el.dataset.id ?? "";
    switch (el.dataset.act) {
      case "allow": return this.decide(id, "allow");
      case "deny": return this.decide(id, "deny");
      // The call and the browser answer to what he says, so these say it for him (as the old banner did).
      case "answer": return this.tell("I'll take this call myself.", { call: true });
      case "rose-answers": return this.tell("Answer the call for me and tell me what they say.", { call: true });
      case "decline": return this.tell("Decline the call.", { endCall: true });
      case "end-call": return this.tell("End the call.", { endCall: true });
      case "takeover": return this.tell("Stop what you're doing in Chrome, I'm taking over.", { control: true });
      case "stop-control": return this.tell("Stop what you're doing in Chrome.", { control: true });
      case "open": void Bridge.openSettingsWindow(); this.state.unread = 0; this.state.peek = null; return this.draw();
      case "mute": return void Bridge.roseMute("toggle").then((m) => {
        if (typeof m === "boolean") this.state.muted = m;
        this.draw();
      });
    }
  }

  private tell(text: string, o: { call?: boolean; endCall?: boolean; control?: boolean }) {
    void Bridge.roseTell(text);
    if (o.endCall) this.state.call = null;
    if (o.call && this.state.call) this.state.call.state = "call";
    if (o.control) this.state.control = null;
    this.draw();
  }

  // ── Drawing ────────────────────────────────────────────────────────────────

  draw() {
    const now = Date.now();
    if (this.paused) {
      this.stage.innerHTML = "";
      this.setTone(null);
      this.report();
      return;
    }
    const v = pickView(this.state, now);
    this.root.dataset.tone = glowTone(v);
    const html = this.html(v, now);
    const key = v.kind + "|" + html;
    if (key !== this.lastKey) {
      this.lastKey = key;
      this.stage.innerHTML = html;
    }
    this.setTone(frameFor(v));
    this.report();
  }

  private setTone(tone: FrameTone | null) {
    if (tone === this.lastTone) return;
    this.lastTone = tone;
    void Bridge.setFrame(tone);
  }

  /** Tells Rust where the notch is, so the rest of the strip stays click-through. */
  private report() {
    requestAnimationFrame(() => {
      const zone = this.stage.querySelector<HTMLElement>(".hit, .cap .body, .tinyc, .tagw");
      let r = { x: 0, y: 0, w: 0, h: 0 };
      if (zone) {
        const b = zone.getBoundingClientRect();
        r = { x: Math.round(b.left), y: 0, w: Math.round(b.width), h: Math.round(b.bottom) };
      }
      const key = `${r.x},${r.y},${r.w},${r.h}`;
      if (key === this.rectKey) return;
      this.rectKey = key;
      void Bridge.setIslandRect(r.x, r.y, r.w, r.h);
    });
  }

  private html(v: View, now: number): string {
    const cap = (big: string, sub = "", acts = "", cls = "") =>
      `<div class="cap on ${cls}"><div class="scrim"></div><div class="body"><div class="big">${big}</div>${sub ? `<div class="sub">${sub}</div>` : ""}${acts ? `<div class="acts">${acts}</div>` : ""}</div></div>`;
    const b = (cls: string, label: string, act: string, id = "") => `<button class="t-btn ${cls}" data-act="${act}"${id ? ` data-id="${esc(id)}"` : ""}>${label}</button>`;

    switch (v.kind) {
      case "rest":
        return `<div class="cap rest"><div class="scrim"></div><div class="hit" aria-label="ROSE"></div></div>`;
      case "summary": {
        const live: string[] = [];
        const t = this.state.timers[0];
        if (t) live.push(`${esc(t.label)} ${clock(timerLeft(t, now))}`);
        const working = Object.values(this.state.running);
        if (working.length) live.push(working.length === 1 ? `${esc(working[0])} is working` : `${working.length} agents working`);
        if (this.state.unread) live.push(`${this.state.unread} waiting in ROSE`);
        const d = new Date(now);
        return `<div class="cap on k-summary"><div class="scrim"></div><div class="body"><div class="big time" data-clock>${hhmm(d)}</div>
          <div class="sub">${d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" })}</div>
          <div class="sub">${live.length ? live.join(" · ") : "All quiet"}</div>
          <div class="acts">${b("", this.state.muted ? "Unmute ROSE" : "Mute ROSE", "mute")}${b("", "Open ROSE", "open")}</div></div></div>`;
      }
      case "voice":
        if (v.phase === "speaking") return cap(esc(cut(v.reply || "…", 120)), "ROSE");
        return `<div class="tinyc"><span class="pdot"></span>${{ listening: "Listening", thinking: "Thinking", working: "Working on it" }[v.phase]}${v.heard ? ` <span>${esc(cut(v.heard, 80))}</span>` : ""}</div>`;
      case "approval": {
        const a = v.approval;
        const more = v.more > 0 ? ` · <b class="more">+${v.more} waiting</b>` : "";
        const sub = `<code>${esc(cut(a.command, 90))}</code> · asked by ${esc(a.agent)}${more}`;
        const buttons = b("", "Deny", "deny", a.requestId) + b("p", "Allow", "allow", a.requestId);
        if (!a.urgent) return cap(`${esc(cut(a.title, 64))}?`, sub, buttons, "k-approval");
        return `<div class="cap on k-approval"><div class="scrim"></div><div class="body"><div class="big">${esc(cut(a.title, 64))}?</div>
          <div class="sub">${sub}</div><div class="sub say">${EQ}Say “yes” or “no”</div><div class="acts">${buttons}</div></div></div>`;
      }
      case "call": {
        const c = v.call;
        const more = v.more > 0 ? ` · <b class="more">+${v.more} waiting</b>` : "";
        if (c.state === "ringing") {
          return cap(`${esc(c.name)} is calling`, `${esc(c.app)}${more}`, b("c", "Decline", "decline") + b("", "ROSE answers", "rose-answers") + b("p", "Answer", "answer"), "k-call");
        }
        return cap(`On a call with ${esc(c.name)}`, `${esc(c.app)}${more}`, b("c", "End call", "end-call"), "k-call");
      }
      case "control":
        return cap("ROSE is using Chrome", esc(cut(v.control.detail, 100)), b("", "Take over", "takeover") + b("c", "Stop", "stop-control"), "k-control");
      case "offline":
        return cap("Reconnecting to ROSE", "Trying again…", "", "k-offline");
      case "timer":
        return `<div class="tagw"><div class="string"></div><div class="tag"><div class="tm" data-live-time>${clock(timerLeft(v.timer, now))}</div><div class="sub">${esc(v.timer.label)}</div></div></div>`;
      case "peek":
        return cap(esc(cut(v.peek.title, 110)), esc(cut(v.peek.sub, 110)), v.peek.action ? b("", "Open", "open") : "", `k-${v.peek.kind}`);
    }
  }

  // ── Dev only: try every state in a plain browser (npm run dev) ─────────────

  demo(name: string) {
    const now = Date.now();
    const s = this.state;
    const run = (p: Parameters<typeof applyHook>[1]) => applyHook(s, p, now);
    s.approvals = []; s.call = null; s.control = null; s.voice = null; s.offline = false; s.peek = null;
    switch (name) {
      case "listening": applyPush(s, { op: "voice", phase: "listening", heard: "restart the jellyfin container on the" }, now); break;
      case "speaking": applyPush(s, { op: "voice", phase: "speaking", reply: "All good: up 12 days, disk 61% full." }, now); break;
      case "urgent": run({ hook_event_name: "PermissionRequest", rose_agent: "rose", request_id: "d1", tool_name: "ROSE plan", tool_input: { command: "Restart jellyfin on server: docker restart jellyfin on server" } }); break;
      case "routine": run({ hook_event_name: "PermissionRequest", rose_agent: "codex", request_id: "d2", tool_name: "Bash", tool_input: { command: "npm install" } }); break;
      case "call": run({ hook_event_name: "RoseNotification", rose_agent: "app-whatsapp", kind: "ringing", sender: "Arjun" }); break;
      case "control": applyPush(s, { op: "control", active: true, detail: "Filling in a form on vercel.com" }, now); break;
      case "message": run({ hook_event_name: "RoseNotification", rose_agent: "app-instagram", kind: "message", sender: "Arjun", text: "bro check the repo, the build is red" }); break;
      case "agent": run({ hook_event_name: "PreToolUse", rose_agent: "codex" }); run({ hook_event_name: "Stop", rose_agent: "codex", last_assistant_message: "Refactored the auth middleware, tests pass." }); break;
      case "timer": applyPush(s, { op: "timer", duration: "25 minutes", label: "Focus" }, now); break;
      case "offline": applyPush(s, { op: "voice", phase: "offline" }, now); break;
      case "hover": s.hover = true; break;
      default: s.hover = false;
    }
    this.lastKey = "";
    this.draw();
  }
}

function hhmm(d: Date): string {
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

export { IS_TAURI };
