// Runs inside web.whatsapp.com. Sends one message, but only after checking
// the open chat is the right person, and confirms it shows as sent.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs, stepMs = 250) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const v = fn();
    if (v) return v;
    await sleep(stepMs);
  }
  return null;
}

const norm = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");

function headerTitle() {
  const header = document.querySelector("#main header");
  if (!header) return "";
  const titled = header.querySelector("span[title], span[dir='auto']");
  return (titled && (titled.getAttribute("title") || titled.textContent)) || header.textContent || "";
}

function composer() {
  return document.querySelector("#main footer div[contenteditable='true']");
}

function sendButton() {
  return document.querySelector(
    "#main footer button[aria-label='Send'], #main footer span[data-icon='send'], #main footer span[data-icon='wds-ic-send-filled']"
  );
}

function lastOutgoingText() {
  const outs = document.querySelectorAll("#main .message-out");
  const last = outs[outs.length - 1];
  if (!last) return "";
  const t = last.querySelector(".selectable-text, span[dir='ltr'], span[dir='auto']");
  return (t && t.innerText) || last.innerText || "";
}

function invalidNumberPopup() {
  const txt = document.body.innerText || "";
  return /phone number shared via url is invalid/i.test(txt);
}

async function send({ chat, phone, text }) {
  const box = await waitFor(() => composer() || (invalidNumberPopup() ? "invalid" : null), 25000);
  if (!box) return { ok: false, error: "the chat didn't open (is WhatsApp Web logged in?)" };
  if (box === "invalid") return { ok: false, error: "that number isn't on WhatsApp" };

  // Check we're in the right chat before typing anything.
  const title = headerTitle();
  const okName = chat && norm(title).includes(norm(chat).slice(0, 20));
  const okPhone = phone && norm(title).includes(phone.slice(-10));
  if (!okName && !okPhone) {
    return { ok: false, error: `the open chat is "${title.trim()}", not ${chat || phone}; nothing was typed` };
  }

  box.focus();
  document.execCommand("selectAll", false, null);
  document.execCommand("delete", false, null);
  // insertText keeps line breaks as typed and works with WhatsApp's editor.
  const lines = String(text).split("\n");
  lines.forEach((line, i) => {
    if (i) document.execCommand("insertLineBreak");
    document.execCommand("insertText", false, line);
  });
  await sleep(300);
  const before = lastOutgoingText();
  const btn = await waitFor(sendButton, 3000);
  if (!btn) return { ok: false, error: "couldn't find the send button" };
  (btn.closest("button") || btn).click();

  const want = norm(text).slice(0, 40);
  const seen = await waitFor(() => {
    const now = lastOutgoingText();
    return now !== before && norm(now).includes(want) ? now : null;
  }, 10000);
  if (!seen) return { ok: false, error: "the message didn't appear as sent; check WhatsApp Web" };
  return { ok: true, verified: true, id: "web-" + Date.now() };
}

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg && msg.op === "send") {
    send(msg).then(reply);
    return true; // keep the channel open for the async reply
  }
  return false;
});
