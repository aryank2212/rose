// Rose Notch, Orange: what the notch shows and why. No DOM here, so it can be tested alone.
//
// The notch shows one thing at a time. The order is fixed: a call, an approval, ROSE using Chrome, the
// voice, anything that lost its connection, a short peek (a message, a finished agent, a timer, a job),
// the hover menu, and last the resting glow. Three things take the whole screen edge (the Frame): a call,
// an urgent approval, and ROSE using Chrome.

import { agentName, validateAgent } from "../island/agents";

/** The Frame's colour: amber needs your yes, green is a call, orange is ROSE at work. */
export type FrameTone = "warn" | "ok" | "live";

export interface Approval {
  requestId: string;
  agent: string;
  title: string;
  command: string;
  urgent: boolean;
}

export interface Call {
  id: string;
  name: string;
  app: string;
  /** "ringing" while it rings, "call" while ROSE or he is on it. */
  state: "ringing" | "call";
  /** Epoch ms when it appeared: a call whose end never arrived must not hold the screen forever. */
  since: number;
}

export interface Timer {
  id: string;
  label: string;
  /** Epoch ms when it ends. */
  endsAt: number;
  durationMs: number;
}

export type VoicePhase = "listening" | "thinking" | "working" | "speaking";

/** A short notice: shown for a few seconds, then it goes back to the glow. */
export interface Peek {
  id: string;
  kind: "message" | "agentdone" | "timer" | "job" | "machine" | "done" | "control-ended";
  title: string;
  sub: string;
  /** A button the notice offers, if any. */
  action?: "open-rose";
  until: number;
}

export interface Control {
  /** What ROSE is doing in the browser, one line. */
  detail: string;
  since: number;
}

export interface NotchState {
  approvals: Approval[];
  call: Call | null;
  control: Control | null;
  voice: { phase: VoicePhase; heard: string; reply: string } | null;
  offline: boolean;
  muted: boolean;
  timers: Timer[];
  peek: Peek | null;
  hover: boolean;
  /** Coding agents that are working right now, by pill id. */
  running: Record<string, string>;
  unread: number;
}

export function newState(): NotchState {
  return { approvals: [], call: null, control: null, voice: null, offline: false, muted: false, timers: [], peek: null, hover: false, running: {}, unread: 0 };
}

export type View =
  | { kind: "rest" }
  | { kind: "summary" }
  | { kind: "voice"; phase: VoicePhase; heard: string; reply: string }
  | { kind: "approval"; approval: Approval; more: number }
  | { kind: "call"; call: Call; more: number }
  | { kind: "control"; control: Control }
  | { kind: "offline" }
  | { kind: "timer"; timer: Timer }
  | { kind: "peek"; peek: Peek };

/** What goes on the screen edge for a view, if anything. */
export function frameFor(v: View): FrameTone | null {
  if (v.kind === "call") return "ok";
  if (v.kind === "approval" && v.approval.urgent) return "warn";
  if (v.kind === "control") return "live";
  return null;
}

export function pickView(s: NotchState, now: number): View {
  if (s.call) {
    return { kind: "call", call: s.call, more: s.approvals.length };
  }
  if (s.approvals.length) {
    // Urgent ones first: the order they came in otherwise.
    const sorted = [...s.approvals].sort((a, b) => Number(b.urgent) - Number(a.urgent));
    return { kind: "approval", approval: sorted[0], more: sorted.length - 1 };
  }
  if (s.control) return { kind: "control", control: s.control };
  if (s.voice) return { kind: "voice", ...s.voice };
  if (s.offline) return { kind: "offline" };
  if (s.peek && s.peek.until > now) {
    // A timer is shown as the Label tag, everything else as a sentence.
    if (s.peek.kind === "timer") {
      const t = s.timers.find((x) => x.id === s.peek!.id);
      if (t) return { kind: "timer", timer: t };
    }
    return { kind: "peek", peek: s.peek };
  }
  if (s.hover) return { kind: "summary" };
  return { kind: "rest" };
}

// ── Urgency ───────────────────────────────────────────────────────────────────

/**
 * An approval is urgent when saying yes could break something: ROSE's own plans (it only asks for what
 * could), and commands that delete, overwrite, restart, publish or run as root. Everything else is
 * routine and stays a quiet sentence with two buttons.
 */
const RISKY = [
  /\bsudo\b/i,
  /\brm\s+(-\w*[rf]\w*|--recursive|--force)/i,
  /\b(mkfs|fdisk|parted|wipefs|shred)\b/i,
  /\bdd\s+if=/i,
  /\bchmod\s+(-R|0?777)/i,
  /\bchown\s+-R/i,
  /\bgit\s+(push\b.*(--force|-f\b)|reset\s+--hard|clean\s+-\w*f)/i,
  /\bdrop\s+(table|database)\b/i,
  /\b(kill|pkill|killall)\b/i,
  /\bsystemctl\s+(stop|restart|disable|mask|reboot|poweroff)\b/i,
  /\b(reboot|shutdown|poweroff)\b/i,
  /\bdocker\s+(rm|rmi|restart|stop|kill|system\s+prune|compose\s+down)\b/i,
  /\b(pacman\s+-R|apt(-get)?\s+(remove|purge)|dnf\s+(remove|erase))\b/i,
  /\b(npm|yarn|pnpm|cargo)\s+publish\b/i,
  /\bcurl\b[^|\n]*\|\s*(ba|z)?sh\b/i,
  /\bwget\b[^|\n]*\|\s*(ba|z)?sh\b/i,
];

export function isUrgent(tool: string, command: string, agent: string): boolean {
  if (agent === "ROSE") return true;
  if (tool === "ROSE plan") return true;
  const text = `${tool} ${command}`;
  return RISKY.some((r) => r.test(text));
}

const APPROVAL_FIELDS = ["command", "file_path", "path", "url", "pattern", "description"];

/** The one line that says what is being approved. */
export function approvalTarget(tool: string, input: Record<string, unknown>): string {
  for (const field of APPROVAL_FIELDS) {
    const value = input[field];
    if (typeof value === "string" && value.trim()) return value.trim().replace(/\s+/g, " ").slice(0, 200);
  }
  return tool;
}

// ── Time ──────────────────────────────────────────────────────────────────────

/** "25 minutes", "1h 30m", "90s", "10:00", 300 → seconds. 0 when it cannot be read. */
export function parseDuration(input: string | number | undefined | null): number {
  if (typeof input === "number") return Number.isFinite(input) && input > 0 ? input : 0;
  const text = String(input ?? "").trim().toLowerCase();
  if (!text) return 0;
  const clock = text.match(/^(\d+):(\d{1,2})(?::(\d{1,2}))?$/);
  if (clock) return clock[3] ? +clock[1] * 3600 + +clock[2] * 60 + +clock[3] : +clock[1] * 60 + +clock[2];
  let total = 0;
  let found = false;
  for (const m of text.matchAll(/(\d+(?:\.\d+)?)\s*(h(?:ours?|rs?)?|m(?:in(?:ute)?s?)?|s(?:ec(?:ond)?s?)?)/g)) {
    found = true;
    const n = parseFloat(m[1]);
    const unit = m[2][0];
    total += unit === "h" ? n * 3600 : unit === "m" ? n * 60 : n;
  }
  if (found) return Math.round(total);
  const bare = parseFloat(text);
  return Number.isFinite(bare) && bare > 0 ? Math.round(bare * 60) : 0; // a bare number is minutes
}

/** 1450 → "24:10", 3700 → "1:01:40". */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  const two = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${two(m)}:${two(r)}` : `${two(m)}:${two(r)}`;
}

export function timerLeft(t: Timer, now: number): number {
  return Math.max(0, Math.ceil((t.endsAt - now) / 1000));
}

// ── Events in ────────────────────────────────────────────────────────────────

export interface HookPayload {
  hook_event_name?: string;
  rose_agent?: string;
  request_id?: string;
  session_id?: string;
  cwd?: string;
  tool_name?: string;
  tool_input?: Record<string, unknown>;
  last_assistant_message?: string;
  message?: string;
  muted?: boolean;
  kind?: string;
  sender?: string;
  text?: string;
}

/** What the caller has to do besides redraw. */
export interface Effects {
  /** Tell Rust the request arrived (the relay waits 800 ms for it). */
  ack?: string;
  /** Hand these requests back to their agent's own terminal. */
  decline?: string[];
  /** Play this sound. */
  sound?: "pop" | "approval" | "question" | "finish" | "error";
}

/** The agents that can be answered from here (as before: ROSE, Codex, Copilot CLI, Muse Code), and Claude Code. */
const ANSWERABLE = new Set(["rose", "codex", "copilot", "muse"]);

const oneLine = (s: unknown, max: number) => String(s ?? "").replace(/\s+/g, " ").trim().slice(0, max);

function who(p: HookPayload): { id: string; name: string } {
  const a = validateAgent(p.rose_agent);
  if (a) return { id: `agent_${a}`, name: a === "rose" ? "ROSE" : agentName(a) };
  return { id: "claude", name: "Claude Code" };
}

const PEEK_MS = 5000;
const TURN_OVER = new Set(["Stop", "StopFailure", "UserPromptSubmit", "SessionEnd", "Interrupt"]);

export function applyHook(s: NotchState, p: HookPayload, now: number): Effects {
  const name = p.hook_event_name ?? "";
  if (name === "RoseMute") {
    s.muted = p.muted === true;
    return {};
  }
  const a = who(p);
  const fx: Effects = {};

  // The turn that asked is over (answered in the terminal, interrupted, a new prompt): its card would be lying.
  if (TURN_OVER.has(name)) {
    const gone = s.approvals.filter((x) => x.agent === a.name);
    if (gone.length) {
      s.approvals = s.approvals.filter((x) => x.agent !== a.name);
      fx.decline = gone.map((g) => g.requestId).filter(Boolean);
    }
  }

  switch (name) {
    case "PermissionRequest": {
      const requestId = p.request_id ?? "";
      const agent = validateAgent(p.rose_agent);
      // Only the agents that can be answered from here get a card; the rest ask in their own terminal.
      if (agent && !ANSWERABLE.has(agent)) {
        if (requestId) fx.decline = [requestId];
        return fx;
      }
      const tool = p.tool_name ?? "Tool";
      // Claude Code asking a question is not a permission to grant: the terminal answers it.
      if (tool === "AskUserQuestion") {
        if (requestId) fx.decline = [requestId];
        return fx;
      }
      if (requestId && s.approvals.some((x) => x.requestId === requestId)) return fx;
      const command = approvalTarget(tool, p.tool_input ?? {});
      let title = approvalTitle(tool, command);
      let shown = command;
      if (tool === "ROSE plan") {
        // "Title: step; step" from assistant/notch.py: the title asks, the steps are what will happen.
        const cut = command.indexOf(": ");
        title = cut > 0 ? command.slice(0, cut) : command;
        shown = cut > 0 ? command.slice(cut + 2) : command;
      }
      s.approvals.push({ requestId, agent: a.name, title, command: shown, urgent: isUrgent(tool, command, a.name) });
      if (requestId) fx.ack = requestId;
      fx.sound = "approval";
      return fx;
    }
    case "RoseNotification": {
      const kind = p.kind ?? "message";
      const sender = oneLine(p.sender, 80);
      const text = oneLine(p.text, 200);
      const app = a.id.startsWith("agent_app-") ? agentName(a.id.replace("agent_", "")) : "Message";
      if (kind === "ringing") {
        s.call = { id: "call", name: sender || "Unknown caller", app, state: "ringing", since: now };
        fx.sound = "question";
      } else if (kind === "call") {
        s.call = { id: "call", name: sender || "Unknown caller", app, state: "call", since: now };
      } else if (kind === "ended") {
        s.call = null;
        s.peek = { id: "call-ended", kind: "done", title: "Call ended", sub: sender, until: now + PEEK_MS };
        fx.sound = "finish";
      } else if (kind === "message") {
        s.unread += 1;
        s.peek = { id: `msg-${now}`, kind: "message", title: sender ? `${sender}: ${text}` : text, sub: app, action: "open-rose", until: now + PEEK_MS };
        fx.sound = "pop";
      } else if (kind === "replied") {
        s.peek = { id: `rep-${now}`, kind: "done", title: `ROSE replied to ${sender || "them"}`, sub: app, until: now + PEEK_MS };
      }
      return fx;
    }
    case "UserPromptSubmit":
    case "PreToolUse":
    case "SessionStart":
      if (a.id !== "agent_rose") s.running[a.id] = a.name;
      return fx;
    case "Stop": {
      const wasRunning = a.id in s.running;
      delete s.running[a.id];
      // ROSE's own replies are the voice's business, not a notice. Coding agents get one.
      if (a.id !== "agent_rose" && wasRunning) {
        const line = oneLine((p.last_assistant_message ?? "").split("\n")[0], 160);
        s.peek = { id: `done-${a.id}-${now}`, kind: "agentdone", title: `${a.name} finished`, sub: line, action: "open-rose", until: now + PEEK_MS + 3000 };
        fx.sound = "finish";
      }
      return fx;
    }
    case "StopFailure":
      delete s.running[a.id];
      s.peek = { id: `fail-${now}`, kind: "agentdone", title: `${a.name} stopped`, sub: oneLine(p.message, 160) || "Something went wrong", until: now + PEEK_MS + 3000 };
      fx.sound = "error";
      return fx;
    case "SessionEnd":
      delete s.running[a.id];
      return fx;
    default:
      return fx;
  }
}

function approvalTitle(tool: string, command: string): string {
  const verb: Record<string, string> = { Bash: "Run", Write: "Write", Edit: "Edit", Read: "Read", WebFetch: "Fetch", WebSearch: "Search" };
  const v = verb[tool] ?? tool;
  const short = command.length > 56 ? command.slice(0, 55) + "…" : command;
  return tool === "Bash" ? `Run ${short.split(" ").slice(0, 3).join(" ")}` : `${v} ${short}`;
}

/** The pushes ROSE sends over the live socket (assistant/notch.py): voice, timers, jobs, machines, calls, the browser. */
export interface Push {
  op?: string;
  [k: string]: unknown;
}
const str = (v: unknown) => (typeof v === "string" ? v : typeof v === "number" ? String(v) : "");

export function applyPush(s: NotchState, p: Push, now: number): Effects {
  const fx: Effects = {};
  switch (p.op) {
    case "voice": {
      const phase = str(p.phase);
      if (phase === "idle") {
        s.voice = null;
        s.offline = false;
      } else if (phase === "offline") {
        s.voice = null;
        s.offline = true;
      } else if (phase === "listening" || phase === "thinking" || phase === "working" || phase === "speaking") {
        s.offline = false;
        s.voice = { phase, heard: str(p.heard) || (s.voice?.phase === phase ? s.voice.heard : ""), reply: str(p.reply) };
      }
      return fx;
    }
    case "timer": {
      const seconds = typeof p.seconds === "number" ? p.seconds : parseDuration(str(p.duration));
      if (seconds > 0) {
        const t: Timer = { id: `timer-${now}`, label: str(p.label) || "Timer", endsAt: now + seconds * 1000, durationMs: seconds * 1000 };
        s.timers.push(t);
        s.peek = { id: t.id, kind: "timer", title: t.label, sub: "", until: now + PEEK_MS };
      }
      return fx;
    }
    case "timer-cancel": {
      const label = str(p.label).toLowerCase();
      // No name ("cancel the timer"): all of them. A name: the ones whose label has it.
      s.timers = s.timers.filter((t) => (label ? !t.label.toLowerCase().includes(label) : false));
      if (s.peek?.kind === "timer" && !s.timers.some((t) => t.id === s.peek!.id)) s.peek = null;
      return fx;
    }
    case "job": {
      const status = str(p.status) || "running";
      if (status === "done" || status === "failed") {
        s.peek = { id: `job-${str(p.id)}-${now}`, kind: "job", title: `${str(p.label) || "Job"} ${status === "done" ? "finished" : "failed"}`, sub: str(p.progress), action: "open-rose", until: now + PEEK_MS };
        fx.sound = status === "done" ? "finish" : "error";
      }
      return fx;
    }
    case "machine": {
      const state = str(p.state);
      if (state === "down" || state === "warn") {
        s.peek = { id: `machine-${str(p.id)}-${now}`, kind: "machine", title: `${str(p.name) || "Server"} is ${state === "down" ? "down" : "struggling"}`, sub: str(p.detail), action: "open-rose", until: now + PEEK_MS + 3000 };
        fx.sound = "error";
      }
      return fx;
    }
    case "call": {
      const st = str(p.state);
      if (st === "incoming" || st === "ringing") s.call = { id: "call", name: str(p.name) || "Unknown caller", app: str(p.app) || "Phone", state: "ringing", since: now };
      else if (st === "ended" || st === "missed") s.call = null;
      else if (s.call) s.call.state = "call";
      return fx;
    }
    case "control": {
      // ROSE is driving the browser (assistant/browser_bridge.py), or has stopped.
      if (p.active === false || p.active === "false") {
        if (s.control) s.peek = { id: `ctl-${now}`, kind: "control-ended", title: "ROSE is done in Chrome", sub: s.control.detail, until: now + 3000 };
        s.control = null;
      } else {
        s.control = { detail: str(p.detail) || "Working in your browser", since: s.control?.since ?? now };
      }
      return fx;
    }
    default:
      return fx;
  }
}

/** Remove what has run out, and say whether anything changed (so the caller can redraw). */
/** A ring nobody answered or ended, and ROSE in Chrome with no word of it stopping, give up after this long. */
export const RING_MAX_MS = 2 * 60 * 1000;
export const CONTROL_MAX_MS = 30 * 60 * 1000;

export function expire(s: NotchState, now: number): boolean {
  let changed = false;
  if (s.call && s.call.state === "ringing" && now - s.call.since > RING_MAX_MS) {
    s.call = null;
    changed = true;
  }
  if (s.control && now - s.control.since > CONTROL_MAX_MS) {
    s.control = null;
    changed = true;
  }
  if (s.peek && s.peek.until <= now) {
    s.peek = null;
    changed = true;
  }
  // A finished timer is shown once, then it goes.
  const before = s.timers.length;
  const fin = s.timers.filter((t) => t.endsAt <= now);
  if (fin.length) {
    for (const t of fin) s.peek = { id: `timer-done-${t.id}`, kind: "done", title: `${t.label} is done`, sub: "", until: now + 8000 };
    s.timers = s.timers.filter((t) => t.endsAt > now);
    changed = true;
  }
  return changed || before !== s.timers.length;
}
