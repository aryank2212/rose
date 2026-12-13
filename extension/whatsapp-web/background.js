// Rose WhatsApp Web helper: keeps a socket to Rose on this computer and
// passes "send this message" requests to the WhatsApp Web tab.
// Rose only accepts the socket with the pairing code from `rose pair`.

let ws = null;
let backoff = 1000;

async function settings() {
  const s = await chrome.storage.local.get({ code: "", port: 8766 });
  return s;
}

async function connect() {
  const { code, port } = await settings();
  if (!code) return; // not paired yet
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  ws = new WebSocket(`ws://127.0.0.1:${port}/bridge`);
  ws.onopen = () => { backoff = 1000; ws.send(JSON.stringify({ op: "hello", code })); };
  ws.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    if (msg.op === "wa_send") {
      const result = await sendViaTab(msg);
      ws.send(JSON.stringify({ rid: msg.rid, ...result }));
    } else if (msg.op === "ping") {
      ws.send(JSON.stringify({ rid: msg.rid, ok: true }));
    }
  };
  ws.onclose = () => { ws = null; setTimeout(connect, backoff); backoff = Math.min(backoff * 2, 30000); };
  ws.onerror = () => { try { ws.close(); } catch {} };
}

async function whatsappTab() {
  const tabs = await chrome.tabs.query({ url: "https://web.whatsapp.com/*" });
  if (tabs.length) return tabs[0];
  return await chrome.tabs.create({ url: "https://web.whatsapp.com/", active: false });
}

function waitForComplete(tabId, timeoutMs) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => { chrome.tabs.onUpdated.removeListener(listen); resolve(false); }, timeoutMs);
    function listen(id, info) {
      if (id === tabId && info.status === "complete") {
        clearTimeout(timer); chrome.tabs.onUpdated.removeListener(listen); resolve(true);
      }
    }
    chrome.tabs.onUpdated.addListener(listen);
  });
}

async function sendViaTab(msg) {
  try {
    const tab = await whatsappTab();
    const digits = String(msg.phone || "").replace(/\D/g, "");
    if (!digits) return { ok: false, error: "no phone number for this contact" };
    // Open the chat by number: the most reliable way to land in the right chat.
    await chrome.tabs.update(tab.id, { url: `https://web.whatsapp.com/send?phone=${digits}` });
    await waitForComplete(tab.id, 30000);
    const reply = await chrome.tabs.sendMessage(tab.id, {
      op: "send", chat: msg.chat || "", phone: digits, text: msg.text,
    });
    return reply || { ok: false, error: "WhatsApp Web didn't answer" };
  } catch (e) {
    return { ok: false, error: String(e && e.message || e) };
  }
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.storage.onChanged.addListener(() => { if (ws) ws.close(); connect(); });
// Keep the service worker and socket alive.
chrome.alarms.create("rose-keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ op: "keepalive" }));
  else connect();
});
connect();
