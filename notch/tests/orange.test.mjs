// Rose Notch, Orange (src/orange/model.ts): what the notch shows, in what order, and what is urgent.

import { test } from "node:test";
import assert from "node:assert/strict";
import { applyHook, applyPush, clock, expire, frameFor, isUrgent, newState, parseDuration, pickView, timerLeft } from "../src/orange/model.ts";

const T = 1_000_000;

test("rest is the default, hover opens the summary", () => {
  const s = newState();
  assert.equal(pickView(s, T).kind, "rest");
  s.hover = true;
  assert.equal(pickView(s, T).kind, "summary");
});

test("risky commands are urgent, everyday ones are not", () => {
  assert.equal(isUrgent("Bash", "sudo pacman -S ripgrep", "Claude Code"), true);
  assert.equal(isUrgent("Bash", "rm -rf node_modules", "Codex"), true);
  assert.equal(isUrgent("Bash", "git push --force origin main", "Claude Code"), true);
  assert.equal(isUrgent("Bash", "docker restart jellyfin", "Codex"), true);
  assert.equal(isUrgent("Bash", "npm install", "Codex"), false);
  assert.equal(isUrgent("Bash", "ls -la", "Claude Code"), false);
  assert.equal(isUrgent("Edit", "src/main.ts", "Claude Code"), false);
  // ROSE's own plans are only asked for when something could break.
  assert.equal(isUrgent("ROSE plan", "Restart jellyfin: restart the container", "ROSE"), true);
});

test("a ROSE plan becomes an urgent approval with its steps shown", () => {
  const s = newState();
  const fx = applyHook(s, { hook_event_name: "PermissionRequest", rose_agent: "rose", request_id: "r1", tool_name: "ROSE plan", tool_input: { command: "Restart jellyfin on server: Restart the jellyfin container on server" } }, T);
  assert.equal(fx.ack, "r1");
  const v = pickView(s, T);
  assert.equal(v.kind, "approval");
  assert.equal(v.approval.title, "Restart jellyfin on server");
  assert.equal(v.approval.command, "Restart the jellyfin container on server");
  assert.equal(v.approval.urgent, true);
  assert.equal(frameFor(v), "warn");
});

test("a routine approval gets no Frame", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "PermissionRequest", rose_agent: "codex", request_id: "r2", tool_name: "Bash", tool_input: { command: "npm install" } }, T);
  const v = pickView(s, T);
  assert.equal(v.kind, "approval");
  assert.equal(v.approval.urgent, false);
  assert.equal(frameFor(v), null);
});

test("urgent approvals come first, and a count says what waits", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "PermissionRequest", rose_agent: "codex", request_id: "a", tool_name: "Bash", tool_input: { command: "npm install" } }, T);
  applyHook(s, { hook_event_name: "PermissionRequest", rose_agent: "codex", request_id: "b", tool_name: "Bash", tool_input: { command: "sudo reboot" } }, T);
  const v = pickView(s, T);
  assert.equal(v.approval.requestId, "b");
  assert.equal(v.more, 1);
});

test("agents that cannot be answered from here, and questions, go back to their terminal", () => {
  const s = newState();
  const a = applyHook(s, { hook_event_name: "PermissionRequest", rose_agent: "cursor", request_id: "x", tool_name: "Bash", tool_input: { command: "ls" } }, T);
  assert.deepEqual(a.decline, ["x"]);
  const q = applyHook(s, { hook_event_name: "PermissionRequest", request_id: "y", tool_name: "AskUserQuestion", tool_input: {} }, T);
  assert.deepEqual(q.decline, ["y"]);
  assert.equal(s.approvals.length, 0);
});

test("when the turn is over the card goes and the request is handed back", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "PermissionRequest", request_id: "z", tool_name: "Bash", tool_input: { command: "sudo ls" } }, T);
  const fx = applyHook(s, { hook_event_name: "Stop" }, T + 10);
  assert.deepEqual(fx.decline, ["z"]);
  assert.equal(pickView(s, T + 10).kind, "rest");
});

test("a ringing call outranks an approval, and takes the Frame in green", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "PermissionRequest", rose_agent: "rose", request_id: "p", tool_name: "ROSE plan", tool_input: { command: "x" } }, T);
  applyHook(s, { hook_event_name: "RoseNotification", rose_agent: "app-whatsapp", kind: "ringing", sender: "Arjun" }, T);
  const v = pickView(s, T);
  assert.equal(v.kind, "call");
  assert.equal(v.call.name, "Arjun");
  assert.equal(v.more, 1);
  assert.equal(frameFor(v), "ok");
  applyHook(s, { hook_event_name: "RoseNotification", rose_agent: "app-whatsapp", kind: "ended", sender: "Arjun" }, T + 5);
  assert.equal(pickView(s, T + 5).kind, "approval");
});

test("ROSE using Chrome takes the Frame, and a short notice follows when it stops", () => {
  const s = newState();
  applyPush(s, { op: "control", active: true, detail: "Filling in a form on vercel.com" }, T);
  const v = pickView(s, T);
  assert.equal(v.kind, "control");
  assert.equal(frameFor(v), "live");
  applyPush(s, { op: "control", active: false }, T + 100);
  assert.equal(pickView(s, T + 100).kind, "peek");
  assert.equal(pickView(s, T + 4000).kind, "rest");
});

test("voice outranks a peek; listening, speaking and offline are shown", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "RoseNotification", rose_agent: "app-instagram", kind: "message", sender: "Priya", text: "send the notes" }, T);
  assert.equal(pickView(s, T).kind, "peek");
  applyPush(s, { op: "voice", phase: "listening", heard: "restart the" }, T);
  const v = pickView(s, T);
  assert.equal(v.kind, "voice");
  assert.equal(v.phase, "listening");
  assert.equal(v.heard, "restart the");
  applyPush(s, { op: "voice", phase: "idle" }, T);
  applyPush(s, { op: "voice", phase: "offline" }, T);
  assert.equal(pickView(s, T + 60_000).kind, "offline");
  applyPush(s, { op: "voice", phase: "idle" }, T);
  assert.equal(pickView(s, T + 60_000).kind, "rest");
});

test("a message peeks for five seconds then lands in the window", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "RoseNotification", rose_agent: "app-instagram", kind: "message", sender: "Priya", text: "hi" }, T);
  assert.equal(s.unread, 1);
  assert.equal(pickView(s, T + 4999).kind, "peek");
  assert.equal(expire(s, T + 5001), true);
  assert.equal(pickView(s, T + 5001).kind, "rest");
});

test("a coding agent that was working gets a finished notice, ROSE's own replies do not", () => {
  const s = newState();
  applyHook(s, { hook_event_name: "PreToolUse", rose_agent: "codex", tool_name: "Bash" }, T);
  applyHook(s, { hook_event_name: "Stop", rose_agent: "codex", last_assistant_message: "Refactored auth.\nMore" }, T + 1);
  const v = pickView(s, T + 2);
  assert.equal(v.kind, "peek");
  assert.equal(v.peek.title, "Codex finished");
  assert.equal(v.peek.sub, "Refactored auth.");
  const s2 = newState();
  applyHook(s2, { hook_event_name: "UserPromptSubmit", rose_agent: "rose" }, T);
  applyHook(s2, { hook_event_name: "Stop", rose_agent: "rose", last_assistant_message: "All good" }, T + 1);
  assert.equal(pickView(s2, T + 2).kind, "rest");
});

test("durations read the way people say them", () => {
  assert.equal(parseDuration("25 minutes"), 1500);
  assert.equal(parseDuration("1h 30m"), 5400);
  assert.equal(parseDuration("90s"), 90);
  assert.equal(parseDuration("10:00"), 600);
  assert.equal(parseDuration(300), 300);
  assert.equal(parseDuration("soon"), 0);
  assert.equal(clock(1450), "24:10");
  assert.equal(clock(3700), "1:01:40");
});

test("a timer shows as the tag when set, counts down, and says when it is done", () => {
  const s = newState();
  applyPush(s, { op: "timer", duration: "25 minutes", label: "Focus" }, T);
  const v = pickView(s, T + 1000);
  assert.equal(v.kind, "timer");
  assert.equal(timerLeft(v.timer, T + 10_000), 1490);
  assert.equal(expire(s, T + 1_500_001), true);
  const done = pickView(s, T + 1_500_001);
  assert.equal(done.kind, "peek");
  assert.equal(done.peek.title, "Focus is done");
  assert.equal(s.timers.length, 0);
});

test("a ring nobody ends, and a Chrome signal that never stops, give up on their own", () => {
  const s = newState();
  applyPush(s, { op: "call", state: "incoming", name: "Arjun" }, T);
  assert.equal(pickView(s, T + 1000).kind, "call");
  assert.equal(expire(s, T + 121_000), true);
  assert.equal(pickView(s, T + 121_000).kind, "rest");
  // a call in progress is not a ring: it stays until it ends
  applyPush(s, { op: "call", state: "incoming", name: "Arjun" }, T);
  applyPush(s, { op: "call", state: "connected" }, T + 1000);
  assert.equal(expire(s, T + 600_000), false);
  assert.equal(pickView(s, T + 600_000).kind, "call");
  applyPush(s, { op: "call", state: "ended" }, T + 700_000);
  applyPush(s, { op: "control", active: true, detail: "Typing" }, T);
  assert.equal(expire(s, T + 31 * 60_000), true);
  assert.equal(pickView(s, T + 31 * 60_000).kind, "rest");
});

test("cancelling a timer by name keeps the others; with no name it clears them all and the tag", () => {
  const s = newState();
  applyPush(s, { op: "timer", duration: "5 minutes", label: "Tea" }, T);
  applyPush(s, { op: "timer", duration: "25 minutes", label: "Focus" }, T + 1);
  applyPush(s, { op: "timer-cancel", label: "tea" }, T + 2);
  assert.deepEqual(s.timers.map((t) => t.label), ["Focus"]);
  applyPush(s, { op: "timer-cancel", label: "" }, T + 3);
  assert.equal(s.timers.length, 0);
  assert.notEqual(pickView(s, T + 4).kind, "timer");
});
