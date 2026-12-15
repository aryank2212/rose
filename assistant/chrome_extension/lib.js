// Page-side toolkit injected by Rose Hands (window.__jv). Plain DOM events, no debugger bar needed.
// Works through open shadow roots; background.js runs it inside iframes too (J.fid = frame id).
(() => {
  const V = 13;
  // Same version AND same build of the extension: a tab that still holds an older copy of this file (the extension was updated
  // while the page stayed open) is given the new one, whatever the version number says.
  if (window.__jv && window.__jv.v === V && window.__jv.build === (window.__jvBuild || "")) return;
  const J = (window.__jv = { v: V, build: window.__jvBuild || "", n: (window.__jv && window.__jv.n) || 0, fid: (window.__jv && window.__jv.fid) || 0 });

  // ------------------------------------------------------------ basics
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();
  const low = (s) => norm(s).toLowerCase();
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // Closest-match helpers: accents, punctuation, emoji and word order must not decide whether "Send message" is found.
  const fold = (s) => String(s || "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
  const toks = (s) => fold(s).split(" ").filter(Boolean);
  const lev = (a, b, max) => {                                // edit distance, given up on above `max`
    if (Math.abs(a.length - b.length) > max) return max + 1;
    let prev = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i++) {
      const cur = [i]; let rowMin = i;
      for (let j = 1; j <= b.length; j++) {
        cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        rowMin = Math.min(rowMin, cur[j]);
      }
      if (rowMin > max) return max + 1;
      prev = cur;
    }
    return prev[b.length];
  };
  const tokHit = (q, words) => words.some((w) => w === q || (q.length >= 4 && (w.startsWith(q) || q.startsWith(w) && w.length >= 4)) ||
    (q.length >= 4 && lev(q, w, q.length >= 8 ? 2 : 1) <= (q.length >= 8 ? 2 : 1)));
  const deep = (sel, root = document) => {                    // querySelectorAll that also looks inside open shadow roots
    const out = [], seen = new Set();
    const walk = (r) => {
      if (seen.has(r)) return; seen.add(r);
      for (const e of r.querySelectorAll(sel)) out.push(e);
      for (const h of r.querySelectorAll("*")) if (h.shadowRoot) walk(h.shadowRoot);
    };
    walk(root);
    return out;
  };
  const vis = (e) => {
    if (!e || !e.isConnected) return false;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const s = getComputedStyle(e);
    return s.visibility !== "hidden" && s.display !== "none" && s.opacity !== "0";
  };
  const INTERACTIVE = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],[role=tab],' +
    '[role=menuitem],[role=menuitemradio],[role=menuitemcheckbox],[role=checkbox],[role=radio],[role=switch],[role=option],' +
    '[role=combobox],[role=textbox],[role=searchbox],[role=listitem],[role=row],[role=gridcell],[role=treeitem],[role=slider],' +
    '[contenteditable=""],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"]),video,audio';
  const GENERIC = "span,div,li,p,h1,h2,h3,h4,h5,h6,td,th,label,img[alt],svg[aria-label],summary,dt,dd,legend";
  const EDITABLE = 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=file]):not([type=range]),textarea,[contenteditable=""],[contenteditable=true],[role=textbox],[role=searchbox],[role=combobox]';
  const isEditable = (e) => !!e && e.nodeType === 1 && e.matches && e.matches(EDITABLE);

  const label = (e) => {
    let t = e.getAttribute("aria-label") || "";
    if (!t) {
      const lb = e.getAttribute("aria-labelledby");
      if (lb) t = lb.split(/\s+/).map((id) => { const x = document.getElementById(id); return x ? x.innerText : ""; }).join(" ");
    }
    if (!t && e.matches("[role=listitem],[role=row],[role=gridcell]")) {
      const tt = e.querySelector("span[title]");
      if (tt) t = tt.getAttribute("title") + " " + norm(e.innerText).slice(0, 40);
    }
    t = t || e.getAttribute("title") || e.placeholder || e.getAttribute("aria-placeholder") || "";
    if (!t && e.labels && e.labels[0]) {
      const c = e.labels[0].cloneNode(true);
      c.querySelectorAll("select,input,textarea,button,option").forEach((x) => x.remove());
      t = c.textContent;
    }
    if (!t) t = e.innerText || (e.tagName === "INPUT" && /button|submit|reset/.test(e.type) ? e.value : "") || e.alt || e.name || "";
    if (!t) { const im = e.querySelector && e.querySelector("img[alt],[aria-label],[data-icon],svg title"); if (im) t = im.alt || im.getAttribute("aria-label") || im.getAttribute("data-icon") || im.textContent || ""; }
    return norm(t).slice(0, 90);
  };
  const kindOf = (e) => {
    const t = e.tagName;
    if (t === "A") return "link";
    if (t === "INPUT") return "input:" + (e.type || "text");
    if (t === "TEXTAREA") return "textarea";
    if (t === "SELECT") return "select";
    if (t === "VIDEO" || t === "AUDIO") return t.toLowerCase();
    return e.getAttribute("role") || (e.isContentEditable ? "editor" : t.toLowerCase());
  };
  J.refs = J.refs || {};                                     // ref -> what it was, to find it again after the page re-renders
  const tag = (e) => {
    if (!e.dataset.jv) { J.n++; e.dataset.jv = J.fid ? `f${J.fid}_${J.n}` : String(J.n); }
    J.refs[e.dataset.jv] = { label: label(e), kind: kindOf(e) };
    return e.dataset.jv;
  };
  const describe = (e) => `${kindOf(e)} "${label(e)}"`;
  const state = (e) => {
    const x = [];
    if (e.disabled || e.getAttribute("aria-disabled") === "true") x.push("disabled");
    if (e.checked || e.getAttribute("aria-checked") === "true") x.push("checked");
    if (e.getAttribute("aria-selected") === "true") x.push("selected");
    if (e.getAttribute("aria-expanded")) x.push(e.getAttribute("aria-expanded") === "true" ? "expanded" : "collapsed");
    if (e.tagName === "SELECT") x.push(`value="${norm(e.selectedOptions[0] ? e.selectedOptions[0].text : "")}"`);
    else if (e.type === "password" || /^cc-/.test(e.getAttribute("autocomplete") || "")) x.push("secret field");
    else if (isEditable(e)) { const v = norm(e.value != null && e.tagName !== "DIV" ? e.value : e.innerText).slice(0, 50); if (v) x.push(`value="${v}"`); }
    return x;
  };

  // ------------------------------------------------------------ reading
  J.snapshot = (maxItems = 110, textLen = 1400) => {
    const items = []; let far = 0;
    for (const e of deep(INTERACTIVE)) {
      if (!vis(e)) continue;
      const r = e.getBoundingClientRect();
      if (r.bottom < -80 || r.top > innerHeight * 2.5 || items.length >= maxItems) { far++; continue; }
      const extra = state(e);
      if (r.top > innerHeight || r.bottom < 0) extra.push("below");
      items.push(`[${tag(e)}] ${describe(e)}${extra.length ? " (" + extra.join(", ") + ")" : ""}`);
    }
    const main = document.querySelector("main,[role=main]") || document.body;
    const sel = J.selection();
    const dlg = deep('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]').filter(vis)[0];
    const doc = document.documentElement, pct = Math.round(100 * (scrollY + innerHeight) / Math.max(doc.scrollHeight, 1));
    return `${document.title} - ${location.href}  (scrolled to ${pct}%)\n` +
      (dlg ? `Open dialog: "${label(dlg) || norm(dlg.innerText).slice(0, 60)}"\n` : "") +
      (sel ? `Selected text: "${sel.slice(0, 200)}"\n` : "") +
      (isEditable(document.activeElement) ? `Focused: ${describe(document.activeElement)}\n` : "") +
      `Interactive (${items.length} listed, ${far} further away; scroll for more):\n${items.join("\n")}\n\nPage text: ${norm(main.innerText).slice(0, textLen)}`;
  };
  J.text = (offset = 0, limit = 5000) => {
    const main = document.querySelector("article,main,[role=main]") || document.body;
    const heads = deep("h1,h2,h3").filter(vis).slice(0, 12).map((h) => "# " + norm(h.innerText)).join("\n");
    const t = (main.innerText || "").replace(/\n{3,}/g, "\n\n").trim();
    return `${document.title} - ${location.href}\n${heads ? "Headings:\n" + heads + "\n\n" : ""}Text ${offset}-${Math.min(offset + limit, t.length)} of ${t.length}:\n${t.slice(offset, offset + limit)}`;
  };
  J.selection = () => {
    const a = document.activeElement;
    if (a && (a.tagName === "TEXTAREA" || a.tagName === "INPUT") && a.selectionStart != null && a.selectionEnd > a.selectionStart) return a.value.slice(a.selectionStart, a.selectionEnd);
    return norm(String(getSelection() || ""));
  };
  J.fields = () => deep(EDITABLE).filter(vis).slice(0, 14).map((e) => `[${tag(e)}] ${describe(e)}`).join("; ") || "no text fields";
  J.links = () => deep("a[href]").filter(vis).slice(0, 60).map((a) => `${label(a)} -> ${a.href}`).join("\n");

  // ------------------------------------------------------------ finding
  const SYN = {
    message: ["type a message", "message", "write a message", "write a reply", "reply", "compose", "comment", "chat"],
    search: ["search", "find", "look up", "query", "search or start"],
    email: ["email", "e-mail", "mail"], subject: ["subject"], name: ["name"], password: ["password"], to: ["to", "recipients"],
  };
  J.findField = (q) => {
    const want = low(q); const alts = SYN[want] || [];
    const wf = fold(q), wt = toks(q);
    const fields = deep(EDITABLE + ",select").filter(vis);
    let best = null, bs = 0;
    for (const e of fields) {
      const raw = [label(e), e.name, e.id, e.getAttribute("data-tab"), e.getAttribute("data-testid"), e.getAttribute("autocomplete"), e.getAttribute("aria-label"), e.placeholder, e.getAttribute("title")].join(" ");
      const l = low(raw), lf = fold(raw);
      let s = 0;
      if (l.includes(want)) s = 3;
      for (const a of alts) if (l.includes(a)) s = Math.max(s, 2);
      if (!s && wf && lf.includes(wf)) s = 2.5;                                          // accents, punctuation, case
      if (!s && wt.length && wt.every((t) => tokHit(t, lf.split(" ")))) s = 1.5;         // words in any order, small typos
      if (!s) continue;
      if (want === "message" && e.closest("footer,[data-testid*=compose],form")) s += 2;
      if (want === "message" && e.closest("#side,[role=search]")) s -= 5;                 // never the chat-search box
      if (want === "search" && e.closest("#side,[role=search],header")) s += 1;
      if (s > bs) { bs = s; best = e; }
    }
    if (best) return best;
    // Nothing is called that. A composer is the editable box lowest on the page (chat apps, comment boxes); a search box
    // is one whose type is search; a lone box is the box.
    const open = fields.filter((e) => e.tagName !== "SELECT" && !e.disabled && !e.readOnly && e.type !== "password" && !e.closest("#side,[role=search]"));
    if (/^(message|reply|comment|chat|text|write|compose|post)\b/.test(want) || SYN.message.some((a) => want.includes(a))) {
      const low1 = open.filter((e) => e.matches("[contenteditable],[role=textbox],textarea")).sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom)[0];
      if (low1) return low1;
    }
    if (/search|find|look/.test(want)) { const sr = fields.find((e) => e.type === "search" || e.matches("[role=searchbox]")); if (sr) return sr; }
    return open.length === 1 ? open[0] : null;
  };
  const byRef = (ref) => {
    const e = deep(`[data-jv="${CSS.escape(String(ref))}"]`)[0];
    if (e && e.isConnected) return e;
    const was = J.refs[String(ref)];                           // the page re-rendered and dropped our mark: find the same thing again
    if (!was || !was.label) return null;
    const f = J.find({ text: was.label, kind: was.kind.split(":")[0] });
    if (f.el) tag(f.el);
    return f.el || null;
  };

  J.find = (spec) => {
    if (spec.ref) return { el: byRef(spec.ref), count: 1 };
    const q = low(spec.text || ""), kindQ = low(spec.kind || "");
    if (!q && !kindQ) return { el: null };
    let scope = null;
    if (spec.within) { scope = J.find({ text: spec.within }).el; if (!scope) return { el: null, near: [], why: `container "${spec.within}" not found` }; }
    const pool = deep(INTERACTIVE + "," + GENERIC, scope || document);
    const cands = [], seen = new Set(), seen2 = new Set();
    pool.forEach((e, order) => {
      if (seen.has(e) || !vis(e)) return; seen.add(e);
      if (kindQ && !low(kindOf(e)).includes(kindQ)) return;
      const l = low(label(e));
      let c = 0;
      if (q) {
        if (!l || l.length > 220) return;
        c = l === q ? 0 : l.startsWith(q) ? 1 : new RegExp("\\b" + q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).test(l) ? 2 : l.includes(q) ? 3 : 9;
        if (c === 9) return;
      }
      const r = e.getBoundingClientRect();
      const inView = r.bottom > 0 && r.top < innerHeight;
      cands.push({ e, c, order, l, s: c * 1000 + (e.matches(INTERACTIVE) ? 0 : 200) + Math.min(l.length, 150) + (inView ? 0 : 400) });
    });
    if (!cands.length && q) {                                       // nothing by the plain rules: the closest match, not "nothing found"
      const fq = fold(q), qt = toks(q);
      if (fq) pool.forEach((e, order) => {
        if (seen2.has(e) || !vis(e)) return; seen2.add(e);
        if (kindQ && !low(kindOf(e)).includes(kindQ)) return;
        const lraw = label(e); const lf = fold(lraw);
        if (!lf || lf.length > 220) return;
        let c = 9;
        if (lf === fq) c = 4;
        else if (lf.includes(fq)) c = 5;
        else if (qt.length && qt.every((t) => tokHit(t, lf.split(" ")))) c = 6;
        else if (qt.length >= 2 && qt.filter((t) => tokHit(t, lf.split(" "))).length / qt.length >= 0.7) c = 7;
        if (c === 9) return;
        const r = e.getBoundingClientRect();
        const inView = r.bottom > 0 && r.top < innerHeight;
        cands.push({ e, c, order, l: low(lraw), fuzzy: true, s: c * 1000 + (e.matches(INTERACTIVE) ? 0 : 200) + Math.min(lf.length, 150) + (inView ? 0 : 400) });
      });
    }
    if (!cands.length) {                                           // say what IS there that is nearest, so the next try can be exact
      const qt = toks(q); const near = [];
      if (qt.length) for (const e of pool) {
        if (near.length >= 6) break;
        if (!e.matches(INTERACTIVE) || !vis(e)) continue;
        const l = label(e); const lw = fold(l).split(" ");
        if (l && l.length < 80 && qt.some((t) => t.length >= 3 && tokHit(t, lw)) && !near.includes(l)) near.push(l);
      }
      return { el: null, near };
    }
    if (spec.nth) {                                                 // "the second Reply button"
      const minC = Math.min(...cands.map((c) => c.c));
      let grp = cands.filter((c) => c.c === minC && c.e.matches(INTERACTIVE));
      if (grp.length < spec.nth) grp = cands.filter((c) => c.c <= Math.max(minC, 2));
      grp.sort((a, b) => a.order - b.order);
      const pick = grp[spec.nth - 1];
      return { el: pick && pick.e, count: grp.length, near: grp.slice(0, 6).map((c) => c.l) };
    }
    cands.sort((a, b) => a.s - b.s);
    const best = cands[0];
    const twins = cands.filter((c) => c.c === best.c && c.l === best.l && c.e.matches(INTERACTIVE)).length;
    return { el: best.e, count: twins || 1, near: cands.slice(0, 6).map((c) => c.l), fuzzy: !!best.fuzzy };
  };
  // SPAs render late: look for up to `ms` before giving up
  const waitEl = async (spec, ms) => {
    ms = spec && spec.wait != null ? spec.wait : (ms == null ? 2500 : ms);
    let f = J.find(spec);
    for (let t = 0; !f.el && t < ms; t += 150) { await sleep(150); f = J.find(spec); }
    return f;
  };

  // ------------------------------------------------------------ show what is being done (a brief green ring, no bar)
  const flash = async (el, what) => {
    try {
      const r = el.getBoundingClientRect(), d = document.createElement("div");
      d.style.cssText = `position:fixed;left:${r.left - 3}px;top:${r.top - 3}px;width:${r.width + 6}px;height:${r.height + 6}px;` +
        "border:2px solid #22c55e;border-radius:6px;box-shadow:0 0 12px #22c55e;z-index:2147483647;pointer-events:none;transition:opacity .35s";
      const c = document.createElement("div");
      c.textContent = "Rose: " + what;
      c.style.cssText = "position:absolute;top:-22px;left:0;background:#16a34a;color:#fff;font:11px system-ui;padding:2px 6px;border-radius:4px;white-space:nowrap";
      d.setAttribute("data-jv-ui", "1"); c.setAttribute("data-jv-ui", "1");
      d.appendChild(c); document.documentElement.appendChild(d);
      setTimeout(() => { d.style.opacity = "0"; setTimeout(() => d.remove(), 400); }, 450);
      await sleep(110);
    } catch (e) { /* purely cosmetic */ }
  };

  // ------------------------------------------------------------ mouse
  const fire = (el, type, x, y, extra = {}) => {
    const P = type.startsWith("pointer") && window.PointerEvent ? PointerEvent : MouseEvent;
    el.dispatchEvent(new P(type, { bubbles: !/enter|leave/.test(type), cancelable: true, composed: true, view: window, clientX: x, clientY: y,
      button: extra.button || 0, buttons: /down|move/.test(type) && !/over/.test(type) && extra.held !== false ? 1 : 0, detail: extra.detail || 1,
      pointerId: 1, pointerType: "mouse", isPrimary: true, ctrlKey: !!extra.ctrl, shiftKey: !!extra.shift, ...extra }));
  };
  const center = (el) => {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
  };
  const targetAt = (el, x, y) => {
    let t = document.elementFromPoint(x, y);
    if (!t || !(el.contains(t) || t.contains(el) || (t.getRootNode && t.getRootNode().host && el.contains(t.getRootNode().host)))) t = el;   // covered: aim at the element
    return t;
  };
  const clickEl = async (el, { double = false, right = false, ctrl = false, shift = false } = {}) => {
    const { x, y } = center(el); await sleep(15);
    const t = targetAt(el, x, y), b = right ? 2 : 0, o = { button: b, ctrl, shift };
    for (const ty of ["pointerover", "mouseover", "pointermove", "mousemove", "pointerdown", "mousedown"]) fire(t, ty, x, y, o);
    const f = isEditable(el) ? el : t; if (f.focus) f.focus({ preventScroll: true });
    for (const ty of ["pointerup", "mouseup"]) fire(t, ty, x, y, o);
    if (right) fire(t, "contextmenu", x, y, o);
    else {
      fire(t, "click", x, y, o);
      if (double) {
        for (const ty of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) fire(t, ty, x, y, { ...o, detail: 2 });
        fire(t, "dblclick", x, y, { ...o, detail: 2 });
      }
    }
    return { x, y };
  };
  J.idle = (quiet = 250, max = 1500) => new Promise((res) => {
    let t = setTimeout(done, quiet); const cap = setTimeout(done, max);
    const mo = new MutationObserver(() => { clearTimeout(t); t = setTimeout(done, quiet); });
    mo.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
    function done() { mo.disconnect(); clearTimeout(t); clearTimeout(cap); res(true); }
  });
  // count only page changes, not Rose's own highlight ring
  const realMutations = (recs) => recs.filter((r) => {
    const own = (n) => n && n.nodeType === 1 && (n.hasAttribute("data-jv-ui") || (n.closest && n.closest("[data-jv-ui]")));
    return !(own(r.target) || (r.target.parentElement && own(r.target.parentElement)) ||
             Array.from(r.addedNodes).some(own) || Array.from(r.removedNodes).some(own));
  }).length;
  const miss = (spec, f) => ({ ok: false, notFound: true, err: f.why || `nothing found for ${spec.ref ? "ref " + spec.ref : '"' + (spec.text || spec.kind) + '"'}`, near: f.near });

  J.click = async (spec) => {
    const f = await waitEl(spec);
    if (!f.el) return miss(spec, f);
    const before = location.href; let muts = 0;
    const mo = new MutationObserver((recs) => { muts += realMutations(recs); });
    if (spec.visual !== false) await flash(f.el, "click");
    mo.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
    const pos = await clickEl(f.el, spec);
    await J.idle(150, 1000); mo.disconnect();
    const moved = location.href !== before;
    return { ok: true, desc: describe(f.el), count: f.count, fuzzy: !!f.fuzzy, url: location.href, moved, title: document.title,
             noEffect: muts === 0 && !moved && !(f.el.tagName === "A" && f.el.href), x: pos.x, y: pos.y };
  };
  J.hover = async (spec) => {
    const f = await waitEl(spec);
    if (!f.el) return miss(spec, f);
    const { x, y } = center(f.el); const t = targetAt(f.el, x, y);
    if (spec.visual !== false) await flash(f.el, "hover");
    let muts = 0; const mo = new MutationObserver((recs) => { muts += realMutations(recs); });
    mo.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
    for (const ty of ["pointerover", "mouseover", "pointerenter", "mouseenter", "pointermove", "mousemove"]) fire(t, ty, x, y, { held: false });
    await J.idle(200, 1000); mo.disconnect();
    return { ok: true, desc: describe(f.el), noEffect: muts === 0, x, y };
  };
  J.drag = async (spec, to) => {
    const a = await waitEl(spec), b = await waitEl(to);
    if (!a.el) return miss(spec, a);
    if (!b.el) return miss(to, b);
    const p = center(a.el), q = center(b.el), dt = new DataTransfer();
    const ev = (el, type, pt) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, composed: true, clientX: pt.x, clientY: pt.y, dataTransfer: dt }));
    fire(a.el, "pointerdown", p.x, p.y); fire(a.el, "mousedown", p.x, p.y);
    ev(a.el, "dragstart", p);
    for (let i = 1; i <= 6; i++) {
      const pt = { x: p.x + ((q.x - p.x) * i) / 6, y: p.y + ((q.y - p.y) * i) / 6 };
      const over = document.elementFromPoint(pt.x, pt.y) || b.el;
      fire(over, "mousemove", pt.x, pt.y); ev(over, "dragover", pt);
      await sleep(25);
    }
    ev(b.el, "dragenter", q); ev(b.el, "dragover", q); ev(b.el, "drop", q); ev(a.el, "dragend", q);
    fire(b.el, "mouseup", q.x, q.y); fire(b.el, "pointerup", q.x, q.y);
    await J.idle(200, 1200);
    return { ok: true, desc: `${describe(a.el)} onto ${describe(b.el)}` };
  };
  J.check = async (spec, on = true) => {
    const f = await waitEl(spec);
    if (!f.el) return miss(spec, f);
    let el = f.el;
    if (el.tagName === "LABEL" && el.control) el = el.control;
    const now = el.checked != null && /checkbox|radio/.test(el.type || "") ? el.checked : el.getAttribute("aria-checked") === "true";
    if (now !== on) { if (spec.visual !== false) await flash(el, on ? "tick" : "untick"); await clickEl(el); await J.idle(150, 800); }
    const after = el.checked != null && /checkbox|radio/.test(el.type || "") ? el.checked : el.getAttribute("aria-checked") === "true";
    return after === on ? { ok: true, desc: `${describe(el)} is now ${on ? "checked" : "unchecked"}` } : { ok: false, err: `couldn't set ${describe(el)}` };
  };

  // ------------------------------------------------------------ keyboard & typing
  const ALIAS = { esc: "Escape", escape: "Escape", enter: "Enter", return: "Enter", tab: "Tab", space: " ", spacebar: " ", backspace: "Backspace", delete: "Delete", del: "Delete",
    up: "ArrowUp", down: "ArrowDown", left: "ArrowLeft", right: "ArrowRight", pageup: "PageUp", pagedown: "PageDown", home: "Home", end: "End" };
  const CODES = { Enter: 13, Escape: 27, Tab: 9, Backspace: 8, Delete: 46, ArrowUp: 38, ArrowDown: 40, ArrowLeft: 37, ArrowRight: 39, PageDown: 34, PageUp: 33, Home: 36, End: 35, " ": 32 };
  const SUBMIT = /^(send|search|go|submit|post|reply|ask|save|done|ok|log ?in|sign ?in|next|continue)\b/i;
  const setNative = (el, v) => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);
  };
  const textOf = (el) => norm(el.value != null && el.tagName !== "DIV" ? el.value : el.innerText);
  J.press = (el, spec) => {
    el = el || document.activeElement || document.body;
    const parts = String(spec).split("+").map((x) => x.trim()); let key = parts.pop();
    key = ALIAS[key.toLowerCase()] || (key.length > 1 ? key[0].toUpperCase() + key.slice(1) : key);
    const mods = parts.map((x) => x.toLowerCase());
    const ctrl = mods.includes("ctrl") || mods.includes("control") || mods.includes("cmd") || mods.includes("meta");
    const kc = CODES[key] || (key.length === 1 ? key.toUpperCase().charCodeAt(0) : 0);
    const init = { key, code: key.length === 1 ? (/[a-z]/i.test(key) ? "Key" + key.toUpperCase() : /\d/.test(key) ? "Digit" + key : "") : key, keyCode: kc, which: kc,
      ctrlKey: ctrl, shiftKey: mods.includes("shift"), altKey: mods.includes("alt"), metaKey: mods.includes("meta") || mods.includes("cmd"), bubbles: true, cancelable: true, composed: true };
    const go = el.dispatchEvent(new KeyboardEvent("keydown", init));
    el.dispatchEvent(new KeyboardEvent("keypress", init));
    el.dispatchEvent(new KeyboardEvent("keyup", init));
    if (ctrl && go && key.length === 1) {                                         // editing shortcuts the browser would do itself
      const cmd = { a: "selectAll", c: "copy", x: "cut", z: "undo", y: "redo", b: "bold", i: "italic", u: "underline" }[key.toLowerCase()];
      if (cmd) { document.execCommand(cmd); return { handled: true, how: cmd }; }
    }
    if (!go) return { handled: true, how: "page handled it" };
    if (key.length === 1 && !ctrl && isEditable(el)) { document.execCommand("insertText", false, key); return { handled: true, how: "typed it" }; }
    if (key === "Backspace" && isEditable(el)) { document.execCommand("delete"); return { handled: true, how: "deleted" }; }
    if (key !== "Enter") return { handled: true };
    if (el.tagName === "TEXTAREA" || (el.isContentEditable && !el.closest("form"))) {   // Enter in a multi-line box is a newline
      if (el.tagName === "TEXTAREA") { setNative(el, el.value + "\n"); el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertLineBreak" })); }
      else document.execCommand("insertLineBreak");
      return { handled: true, how: "added a new line" };
    }
    const form = el.form || el.closest("form");
    if (form) { form.requestSubmit ? form.requestSubmit() : form.submit(); return { handled: true, how: "submitted the form" }; }
    for (let p = el, i = 0; p && i < 5; p = p.parentElement, i++) {                      // a nearby Send/Search button
      const b = deep("button,[role=button],input[type=submit]", p).find((x) => vis(x) && SUBMIT.test(label(x)) && !x.disabled);
      if (b) { b.click(); return { handled: true, how: `clicked "${label(b)}"` }; }
    }
    return { handled: false };
  };
  J.key = (spec) => J.press(document.activeElement, spec);

  const typeInto = async (el, text, append) => {
    el.scrollIntoView({ block: "center", behavior: "instant" });
    el.focus({ preventScroll: true });
    if (el.tagName === "SELECT") {
      const o = Array.from(el.options).find((x) => low(x.text) === low(text)) || Array.from(el.options).find((x) => low(x.text).includes(low(text)) || low(x.value) === low(text));
      if (!o) return false;
      el.value = o.value; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    }
    if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
      const prev = append ? el.value : "";
      setNative(el, prev + text);
      el.setSelectionRange && (() => { try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* number inputs */ } })();
      el.dispatchEvent(new InputEvent("beforeinput", { bubbles: true, cancelable: true, inputType: "insertText", data: text }));
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      const sel = getSelection(), r = document.createRange();
      r.selectNodeContents(el);
      if (append) r.collapse(false);
      sel.removeAllRanges(); sel.addRange(r);
      if (!append && norm(el.innerText)) document.execCommand("delete");
      String(text).split("\n").forEach((p, i) => { if (i) document.execCommand("insertLineBreak"); if (p) document.execCommand("insertText", false, p); });
    }
    await sleep(40);
    return el.tagName === "INPUT" && /number|date|time|color|range/.test(el.type) ? true : low(textOf(el)).includes(low(text).slice(0, 40));
  };
  const resolveField = (spec) => {
    if (spec.ref) return { el: byRef(spec.ref), how: "ref " + spec.ref };
    if (spec.field) return { el: J.findField(spec.field), how: `field "${spec.field}"` };
    const all = deep(EDITABLE).filter(vis);
    if (all.length === 1) return { el: all[0], how: "" };
    if (isEditable(document.activeElement)) return { el: document.activeElement, how: "the focused field" };
    return { el: null, how: "" };
  };
  J.type = async (spec, text, opts = {}) => {
    let r = resolveField(spec);
    for (let t = 0; !r.el && t < (spec.wait != null ? spec.wait : 2000) && (spec.field || spec.ref); t += 150) { await sleep(150); r = resolveField(spec); }   // field may still be rendering
    const el = r.el;
    if (!el) return { ok: false, notFound: true, err: `no text field found${r.how ? " for " + r.how : ""}. Say which one with field=… Fields here: ${J.fields()}` };
    if (el.type === "password" || /^cc-|one-time-code/.test(el.getAttribute("autocomplete") || ""))
      return { ok: false, err: `${describe(el)} is a password, card or one-time-code field: I never type those. Please enter it yourself.` };
    if (spec.visual !== false) await flash(el, "typing");
    const ok = await typeInto(el, text, opts.append);
    if (!ok) return { ok: false, retry: "trusted", err: `typing into ${describe(el)} didn't take` };
    let pressed = null;
    if (opts.submit) { await sleep(60); pressed = J.press(el, "Enter"); await J.idle(200, 1200); }
    return { ok: true, field: describe(el), value: textOf(el).slice(0, 60), submitted: pressed, url: location.href };
  };
  J.fill = async (pairs) => {                                                    // ["Name=Sam", "Subscribe=yes", "Country=India"]
    const out = [];
    for (const p of pairs) {
      const i = p.indexOf("="); const field = norm(p.slice(0, i)), val = p.slice(i + 1).trim();
      const bool = /^(true|yes|on|checked|tick|ticked)$/i.test(val) ? true : /^(false|no|off|unchecked|untick)$/i.test(val) ? false : null;
      const box = bool !== null ? J.find({ text: field, kind: "check" }).el || J.find({ text: field, kind: "radio" }).el || J.find({ text: field, kind: "switch" }).el : null;
      if (box) { const r = await J.check({ ref: tag(box) }, bool); out.push(`${field}: ${r.ok ? (bool ? "checked" : "unchecked") : r.err}`); continue; }
      const r = await J.type({ field }, val, {});
      out.push(`${field}: ${r.ok ? "set" : r.err}`);
    }
    return { ok: !out.some((x) => /no text field|didn't/.test(x)), report: out.join("; ") };
  };

  // ------------------------------------------------------------ scrolling, waiting, media
  J.scroll = (dir, amt, spec) => {
    if (spec && (spec.text || spec.ref)) { const f = J.find(spec); if (!f.el) return "not found to scroll to"; f.el.scrollIntoView({ block: "center", behavior: "instant" }); return `scrolled to ${describe(f.el)}`; }
    let el = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
    while (el && el !== document.body && el !== document.documentElement) {
      const s = getComputedStyle(el);
      if (/(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 20) break;
      el = el.parentElement;
    }
    const box = el && el !== document.body && el !== document.documentElement ? el : null;
    const h = (box ? box.clientHeight : innerHeight) * (amt || 0.8);
    const by = (top, left) => (box || window).scrollBy({ top, left, behavior: "instant" });
    const to = (top) => (box || window).scrollTo({ top, behavior: "instant" });
    if (dir === "top") to(0);
    else if (dir === "bottom") to((box || document.documentElement).scrollHeight);
    else by(dir === "up" ? -h : dir === "down" ? h : 0, dir === "left" ? -h : dir === "right" ? h : 0);
    return box ? `scrolled ${dir} inside ${low(label(box)) || box.tagName.toLowerCase()}` : `scrolled ${dir}`;
  };
  J.waitFor = async (text, gone, ms = 8000) => {
    const q = low(text), has = () => low(document.body.innerText).includes(q) || !!J.find({ text }).el;
    for (let t = 0; t < ms; t += 150) { if (gone ? !has() : has()) return { ok: true }; await sleep(150); }
    return { ok: false, err: `"${text}" ${gone ? "is still" : "never"} on the page after ${Math.round(ms / 1000)}s` };
  };
  const mmss = (s) => !isFinite(s) || !s ? "live" : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  J.media = async (action, value) => {
    const vids = deep("video,audio").filter((v) => v.readyState > 0 || !v.paused);
    const v = vids.sort((a, b) => (b.videoWidth * b.videoHeight) - (a.videoWidth * a.videoHeight))[0];
    if (!v) return { ok: false, err: "no video or audio on this page" };
    const st = () => `${v.paused ? "paused" : "playing"} at ${mmss(v.currentTime)} of ${mmss(v.duration || 0)}, speed ${v.playbackRate}x, ${v.muted ? "muted" : "volume " + Math.round(v.volume * 100) + "%"}`;
    const player = v.closest(".html5-video-player,[class*=player]") || v;
    switch (action) {
      case "play": try { await v.play(); } catch (e) { (player.querySelector(".ytp-play-button") || v).click(); } break;
      case "pause": v.pause(); break;
      case "toggle": if (v.paused) { try { await v.play(); } catch (e) { (player.querySelector(".ytp-play-button") || v).click(); } } else v.pause(); break;
      case "mute": v.muted = true; break;
      case "unmute": v.muted = false; break;
      case "seek": {
        const s = String(value || "0").trim();
        if (/^[+-]/.test(s)) v.currentTime = Math.max(0, v.currentTime + parseFloat(s));
        else if (s.includes(":")) v.currentTime = s.split(":").reduce((a, x) => a * 60 + parseFloat(x), 0);
        else v.currentTime = parseFloat(s);
        break;
      }
      case "speed": v.playbackRate = Math.min(4, Math.max(0.25, parseFloat(value) || 1)); break;
      case "volume": v.muted = false; v.volume = Math.min(1, Math.max(0, parseFloat(value) / (parseFloat(value) > 1 ? 100 : 1))); break;
      case "fullscreen": try { document.fullscreenElement ? await document.exitFullscreen() : await player.requestFullscreen(); } catch (e) { return { ok: false, err: "the page needs a real click to go fullscreen" }; } break;
      case "next": { const n = document.querySelector(".ytp-next-button,[aria-label*=Next i]"); if (n) n.click(); else return { ok: false, err: "no Next button" }; break; }
      default: break;
    }
    await sleep(120);
    return { ok: true, state: st() };
  };

  // ------------------------------------------------------------ WhatsApp Web
  // WhatsApp Web changes its markup now and then: every part is found by its ids first, then by what it is called and where it
  // sits on the page (the chat list is on the left, the composer is the lowest editable box on the right).
  const half = () => innerWidth * 0.5;
  const leftOf = (e) => { const r = e.getBoundingClientRect(); return r.left + r.width / 2 < half(); };
  const waEditables = () => deep('[contenteditable="true"],[contenteditable=""],[role="textbox"],input[type=text],input[type=search]').filter(vis);
  const wa = {
    search: () => deep('#side [contenteditable="true"][role="textbox"], #side [contenteditable="true"][data-tab="3"], #side input[type=text], #side [contenteditable="true"]')[0]
      || waEditables().find((e) => /search|start a new chat/i.test(label(e) + " " + (e.getAttribute("data-tab") || "")) && leftOf(e))
      || waEditables().filter(leftOf).sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)[0],
    box: () => deep('footer [contenteditable="true"][role="textbox"], #main footer [contenteditable="true"], footer div[contenteditable="true"], [contenteditable="true"][data-tab="10"]')[0]
      || waEditables().filter((e) => !leftOf(e) && /message|type a/i.test(label(e) + " " + (e.getAttribute("aria-placeholder") || ""))).sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom)[0]
      || waEditables().filter((e) => !leftOf(e)).sort((a, b) => b.getBoundingClientRect().bottom - a.getBoundingClientRect().bottom)[0],
    rows: () => {
      const by = deep('#pane-side [role="listitem"], #pane-side [role="row"], #pane-side [data-testid="cell-frame-container"]').filter(vis);
      if (by.length) return by;
      return deep('[role="listitem"],[role="row"],[role="gridcell"]').filter((r) => vis(r) && leftOf(r) && r.querySelector("span[title],span[dir=auto]")).slice(0, 60);
    },
    title: () => {
      const t = document.querySelector('#main header span[title], #main header [data-testid="conversation-info-header-chat-title"]');
      if (t) return t.getAttribute("title") || norm(t.textContent);
      const h = deep("header").filter((x) => vis(x) && !leftOf(x))[0];                 // the open chat's header, on the right
      if (!h) return "";
      const sp = h.querySelector("span[title]") || h.querySelector("span[dir=auto]");
      return sp ? (sp.getAttribute("title") || norm(sp.textContent)) : norm((h.innerText || "").split("\n")[0]);
    },
    rowTitle: (r) => { const t = r.querySelector("span[title]") || r.querySelector("span[dir=auto]"); return norm(t ? (t.getAttribute("title") || t.textContent) : r.innerText.split("\n")[0]); },
  };
  J.waState = () => ({ onWA: location.host.includes("whatsapp.com"), ready: !!wa.search(), chat: wa.title() });
  J.waChat = async (name) => {
    const sb = wa.search();
    if (!sb) return { ok: false, err: "WhatsApp Web isn't ready (chat list not found): is it loaded and logged in?" };
    const q = low(name);
    if (low(wa.title()) === q) return { ok: true, chat: wa.title(), note: "already open" };
    await flash(sb, "finding " + name);
    // Search for the name as given; if nothing like it shows, for the plain name (no emoji or brackets), then its first words.
    const plain = fold(name), words1 = plain.split(" ").filter(Boolean);
    const queries = [name, plain, words1.slice(0, 2).join(" "), words1[0] && words1[0].length >= 3 ? words1[0] : ""].filter((x, i, a) => x && a.indexOf(x) === i);
    let best = null, list = [];
    for (const typed of queries) {
      if (!(await typeInto(sb, typed, false))) return { ok: false, err: "couldn't type into the WhatsApp search box" };
      let prev = "";
      for (let i = 0; i < (typed === name ? 30 : 15); i++) {                  // up to ~3 s for results
        await sleep(i ? 100 : 60);
        list = wa.rows().map((r) => ({ r, t: wa.rowTitle(r) }));
        const fq = fold(name), qt = toks(name);
        const scored = list.map((x) => {
          const lt = fold(x.t), words = lt.split(" ");
          const s = low(x.t) === q ? 0 : low(x.t).startsWith(q) ? 1 : low(x.t).includes(q) ? 2 : q.split(" ").every((w) => low(x.t).includes(w)) ? 3
            : lt === fq ? 0.5 : (fq && (lt.includes(fq) || (lt.length >= 4 && fq.includes(lt)))) ? 3.5                       // emoji, brackets, accents
            : (qt.length && qt.every((t) => tokHit(t, words))) ? 4 : 9;
          return { ...x, s };
        }).filter((x) => x.s < 9).sort((a, b) => a.s - b.s);
        if (scored[0] && (scored[0].s === 0 || (scored[0].t === prev && i >= 2))) { best = scored[0]; break; }   // exact, or stable twice
        prev = scored[0] ? scored[0].t : "";
      }
      if (best) break;
    }
    if (!best) return { ok: false, err: `no WhatsApp chat matching "${name}". Chats shown: ${list.slice(0, 6).map((x) => x.t).join(", ") || "none"}` };
    await clickEl(best.r);
    await J.idle(250, 1500);
    for (let i = 0; i < 10 && !low(wa.title()).includes(low(best.t).slice(0, 12)); i++) await sleep(100);
    const now = wa.title();
    if (now) {                                                   // leave WhatsApp tidy: full chat list back, cursor in the message box
      await typeInto(sb, "", false); J.press(sb, "Escape");
      const box = wa.box(); if (box) box.focus({ preventScroll: true });
    }
    return now ? { ok: true, chat: now } : { ok: false, err: `clicked "${best.t}" but the chat didn't open` };
  };
  J.waSend = async (text) => {
    const box = wa.box();
    if (!box) return { ok: false, err: "no WhatsApp message box: open a chat first (wa_chat)" };
    const chat = wa.title();
    if (!(await typeInto(box, text, false))) return { ok: false, err: "couldn't type into the message box" };
    await sleep(80);
    const btn = document.querySelector('footer button[aria-label="Send"], footer [data-icon="send"], [data-testid="send"], footer span[data-icon="wds-ic-send-filled"]');
    if (btn) await clickEl(btn.closest("button,[role=button]") || btn); else J.press(box, "Enter");
    await J.idle(250, 1500);
    const left = norm(box.innerText);
    if (left && left.includes(norm(text).slice(0, 20))) { J.press(box, "Enter"); await J.idle(250, 1000); }
    return norm(box.innerText).includes(norm(text).slice(0, 20)) ? { ok: false, err: "the message is still in the box; it may not have sent" } : { ok: true, chat };
  };
  // The open chat's last messages, oldest first: [{me, text}] (me = he wrote it). Only what is on screen.
  J.waRecent = (n = 30) => {
    const main = document.querySelector("#main") || (wa.box() && wa.box().closest("section,main,div[role=region],div[tabindex]")?.parentElement) || document.body;
    if (!main || !main.querySelector(".message-out, .message-in")) return { ok: false, err: "no WhatsApp chat is open" };
    const out = [];
    for (const row of main.querySelectorAll(".message-out, .message-in")) {
      const t = row.querySelector(".copyable-text [data-pre-plain-text] .selectable-text, .selectable-text.copyable-text, span.selectable-text");
      const text = norm(t ? t.innerText : "");
      if (text) out.push({ me: row.classList.contains("message-out"), text: text.slice(0, 500) });
    }
    return { ok: true, chat: wa.title(), messages: out.slice(-Math.max(1, Math.min(80, Number(n) || 30))) };
  };
  // ------------------------------------------------------------ Instagram Web (instagram.com/direct), the same three moves as WhatsApp
  const ig = {
    // Instagram's inbox rows were links to /direct/t/<id>; today they are buttons whose text ends in "· 11m" (and "Unread").
    // The notes carousel above them has no such time, so the time is what tells a chat from a note.
    rows: () => {
      const links = deep('a[href^="/direct/t/"]').filter(vis);
      if (links.length) return links;
      return deep('[role="button"],button').filter((e) => vis(e) && /[·•]\s*(\d+\s*[smhdw]\b|now|yesterday|[A-Z][a-z]{2,8}\s+\d{1,2}(:\d{2})?|\d{1,2}:\d{2})/.test(e.innerText || "")).slice(0, 60);
    },
    box: () => deep('[role="main"] div[role="textbox"][contenteditable="true"], div[role="textbox"][contenteditable="true"][aria-label*="essage" i]')[0],
    main: () => document.querySelector('[role="main"]'),
    rowTitle: (r) => norm((r.innerText || "").split("\n").map(norm).filter(Boolean)[0] || ""),
    rowLast: (r) => (r.innerText || "").split("\n").map(norm).filter(Boolean).slice(1).join(" ").slice(0, 80),
    title: () => {                                                  // the open thread's name
      const m = ig.main(); if (!m) return "";
      const h = m.querySelector("header") || m.querySelector('[role="heading"]');
      let line = h ? norm((h.innerText || "").split("\n").map(norm).filter(Boolean)[0] || "") : "";
      if (line) return line;
      // Today's header has no <header>: it holds the call buttons and the chat's name; start from a button and climb to the name.
      const skip = /^(audio call|video call|conversation information|back)$/i;
      const btn = deep('[aria-label="Conversation information"],[aria-label="Audio Call"],[aria-label="Video Call"]', m).filter(vis)[0];
      for (let p = btn, i = 0; p && p !== m && i < 6; p = p.parentElement, i++) {
        const lines = (p.innerText || "").split("\n").map(norm).filter((x) => x && !skip.test(x));
        if (lines.length) return lines[0];
      }
      return "";
    },
    inThread: () => /^\/direct\/t\//.test(location.pathname),
  };
  J.igState = () => ({ onIG: location.host.includes("instagram.com"), ready: ig.rows().length > 0, chat: ig.title(), inThread: ig.inThread(), hasBox: !!ig.box() });
  // Opens a thread by name; with no name, the newest one (Instagram lists the thread with the newest message first).
  J.igChat = async (name) => {
    if (!location.pathname.startsWith("/direct")) return { ok: false, err: "Instagram isn't on its messages page" };
    const q = low(name || "");
    if (q && ig.inThread() && (low(ig.title()) === q || fold(ig.title()) === fold(name))) {                // already in that chat
      const bx = ig.box(); if (bx) bx.focus({ preventScroll: true });
      return { ok: true, chat: ig.title() };
    }
    let rows = [];
    for (let i = 0; i < 40 && !rows.length; i++) { rows = ig.rows(); if (!rows.length) await sleep(150); }
    if (!rows.length) return { ok: false, err: "Instagram's chat list isn't there: is it loaded and logged in?" };
    let pick = null;
    if (!q) pick = rows[0];
    else {
      const scored = rows.map((r) => ({ r, t: ig.rowTitle(r) })).map((x) => ({ ...x, s: low(x.t) === q ? 0 : low(x.t).startsWith(q) ? 1 : low(x.t).includes(q) ? 2 : 9 }))
        .filter((x) => x.s < 9).sort((a, b) => a.s - b.s);
      pick = scored[0] && scored[0].r;
      if (!pick) return { ok: false, err: `no Instagram chat matching "${name}". Chats shown: ${rows.slice(0, 6).map(ig.rowTitle).join(", ")}` };
    }
    const want = ig.rowTitle(pick);
    if (low(ig.title()) !== low(want)) { await clickEl(pick); await J.idle(300, 1800); }
    for (let i = 0; i < 20 && !ig.box(); i++) await sleep(150);
    const now = ig.title() || want;
    const box = ig.box(); if (box) box.focus({ preventScroll: true });
    return ig.box() ? { ok: true, chat: now } : { ok: false, err: `clicked "${want}" but the message box didn't appear` };
  };
  // Who is in the inbox, newest first, without opening anything (opening a chat tells the other person it was seen).
  J.igInbox = async (n = 12) => {
    if (!location.pathname.startsWith("/direct")) return { ok: false, err: "Instagram isn't on its messages page" };
    let rows = [];
    for (let i = 0; i < 40 && !rows.length; i++) { rows = ig.rows(); if (!rows.length) await sleep(150); }
    if (!rows.length) return { ok: false, err: "Instagram's chat list isn't there: is it loaded and logged in?" };
    return { ok: true, chats: rows.slice(0, Math.max(1, Math.min(30, Number(n) || 12))).map((r) => {
      return { name: ig.rowTitle(r), last: ig.rowLast(r) };
    }) };
  };
  J.igSend = async (text, to) => {
    // Never into a box that is not a chat's: the inbox has note and search boxes too. A chat is open when the address says so.
    if (!ig.inThread()) return { ok: false, err: "no Instagram chat is open: open one first (ig_chat)" };
    const box = ig.box();
    if (!box) return { ok: false, err: "no Instagram message box: open a chat first (ig_chat)" };
    const chat = ig.title();
    if (to && chat && fold(chat) !== fold(to) && !fold(chat).startsWith(fold(to) + " ")) return { ok: false, err: `the open Instagram chat is "${chat}", not "${to}": nothing sent` };
    if (!(await typeInto(box, text, false))) return { ok: false, err: "couldn't type into the message box" };
    await sleep(120);
    J.press(box, "Enter");
    await J.idle(300, 1800);
    return norm(box.innerText).includes(norm(text).slice(0, 20)) ? { ok: false, err: "the message is still in the box; it may not have sent" } : { ok: true, chat };
  };
  // The open thread's last messages, oldest first: [{me, text}]. Which side a bubble is on says who wrote it.
  J.igRecent = (n = 30) => {
    const m = ig.main(); if (!m) return { ok: false, err: "no Instagram chat is open" };
    const mid = m.getBoundingClientRect().left + m.getBoundingClientRect().width / 2;
    const out = [], seen = new Set();
    for (const el of m.querySelectorAll('div[dir="auto"], span[dir="auto"]')) {
      if (el.closest("header") || el.closest('[role="textbox"]') || el.querySelector('div[dir="auto"]')) continue;
      const text = norm(el.innerText); if (!text || text.length > 600 || seen.has(el) ) continue;
      seen.add(el);
      const r = el.getBoundingClientRect(); if (!r.width) continue;
      out.push({ me: r.left + r.width / 2 > mid + 40, text, y: r.top });
    }
    out.sort((a, b) => a.y - b.y);
    return { ok: true, chat: ig.title(), messages: out.slice(-Math.max(1, Math.min(80, Number(n) || 30))).map(({ me, text }) => ({ me, text })) };
  };
  // ------------------------------------------------------------ calls (WhatsApp Web voice calls, Google Meet)
  const btn = (re) => deep("button,[role=button],[aria-label],[data-icon]").filter(vis).find((e) => re.test(label(e) || e.getAttribute("data-icon") || ""));
  const clickBtn = async (b) => { if (!b) return false; await clickEl(b.closest("button,[role=button]") || b); return true; };
  J.callState = () => {
    const meet = location.host === "meet.google.com", wa = location.host.endsWith("whatsapp.com");
    if (!meet && !wa) return null;
    const text = low(document.body.innerText).slice(0, 5000);
    const mb = btn(/turn (on|off) microphone|^(un)?mute\b|(un)?mute microphone/i);
    const ml = mb ? low(label(mb)) : "";
    const mic = mb ? (/turn on|unmute/.test(ml) ? "off" : "on") : "?";
    let phase = "none", ui = "", timer = -1;
    if (meet) {
      if (btn(/^(leave call|end call)/i)) phase = "in_call";
      else if (btn(/^(join now|ask to join|switch here|join anyway)/i)) phase = "prejoin";
      else if (/you left the meeting|you've left the meeting|call ended|the meeting has ended|removed from the meeting|you were removed/.test(text)) phase = "ended";
    } else {
      const end = btn(/^(end call|hang up|leave call|cancel call|end)\b/i);
      if (btn(/^(accept|answer)\b/i) && btn(/^(decline|reject)\b/i)) phase = "incoming";
      else if (!end && btn(/^join( call| now| group call| voice call)?$/i) && /\b(call|ongoing)\b/.test(text)) phase = "joinable";   // a group call is running
      else if (end) {
        // look only at the call panel around the End button (not the chat list, whose timestamps look like timers)
        let box = end.closest("button,[role=button]") || end;
        for (let i = 0; i < 8 && box.parentElement; i++) {
          const up = box.parentElement;
          if (up.querySelector("#side,#pane-side,[role=grid],[role=list]") || norm(up.innerText).length > 300) break;   // never swallow the chat list
          box = up;
          const pos = getComputedStyle(box).position;
          if (pos === "fixed" || pos === "absolute" || box.matches("[role=dialog],dialog")) break;                      // reached the call panel itself
        }
        ui = low(box.innerText).slice(0, 120);
        const tm = ui.match(/\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b/);
        timer = tm ? (tm[3] ? +tm[1] * 3600 + +tm[2] * 60 + +tm[3] : +tm[1] * 60 + +tm[2]) : -1;
        // ringing: still calling. in_call ONLY once the call timer is running. connecting: End button but no sign either way.
        phase = /\b(calling|ringing|connecting|waiting for|trying to connect|reconnecting)\b/.test(ui) ? "ringing" : timer >= 1 ? "in_call" : "connecting";
      }
      else if (/\b(no answer|call declined|didn't answer|call ended|unavailable)\b/.test(text.slice(0, 600))) phase = "ended";
    }
    const buttons = phase === "none" ? "" : deep("button,[role=button]").filter(vis).map(label).filter(Boolean).slice(0, 12).join(" | ");
    return { platform: meet ? "meet" : "whatsapp", phase, mic, buttons, ui, timer, code: meet ? (location.pathname.match(/[a-z]{3}-[a-z]{4}-[a-z]{3}/i) || [""])[0] : "" };
  };
  J.callStart = async () => {                                         // WhatsApp Web: voice-call the open chat
    let b = btn(/^(voice call|audio call|call)$|voice call|audio call/i) || btn(/^(voice-call|audio-call|call|phone)$/);
    if (!b) return { ok: false, err: "no call button in this chat (is a chat open? is calling available on WhatsApp Web for this account?)" };
    await flash(b.closest("button,[role=button]") || b, "calling");
    await clickBtn(b);
    await sleep(700);
    const menu = btn(/^voice\b/i);                                   // some versions ask Voice / Video
    if (menu) { await clickBtn(menu); await sleep(500); }
    const confirm = btn(/^(call|start call|start voice call|continue|ok)$/i);
    if (confirm && confirm !== b) { await clickBtn(confirm); await sleep(400); }
    return { ok: true };
  };
  J.findLinks = (re) => {                                              // call/meeting links in the open page or chat, newest last
    const rx = new RegExp(re, "gi"), out = [];
    const add = (u) => { u = String(u).replace(/[).,;]+$/, ""); if (u && !out.includes(u)) out.push(u); };
    deep("a[href]").forEach((a) => { const h = a.href || ""; if (new RegExp(re, "i").test(h)) add(h); });
    (document.body.innerText.match(rx) || []).forEach((u) => add(/^https?:/i.test(u) ? u : "https://" + u));
    return out.slice(-6);
  };
  J.waJoinCall = async () => {                                         // join a group call that is already running in this chat
    let b = btn(/^join( call| now| group call| voice call)?$/i);
    if (!b) return { ok: false, err: "no Join button for a call in this chat: there may be no call running, or the button is labelled differently" };
    await flash(b.closest("button,[role=button]") || b, "joining the call");
    await clickBtn(b);
    await sleep(900);
    const dlg = btn(/^(join|join call|join now|join with voice|continue)$/i);
    if (dlg && dlg !== b) { await clickBtn(dlg); await sleep(500); }
    return { ok: true };
  };
  J.callAnswer = async () => (await clickBtn(btn(/^(accept|answer)\b/i))) ? { ok: true } : { ok: false, err: "no incoming call to answer" };
  J.callEnd = async () => (await clickBtn(btn(/^(end call|hang up|leave call|cancel call|leave|end)\b/i))) ? { ok: true } : { ok: false, err: "no call to end on this page" };
  J.callMic = async (on) => {
    const b = btn(/turn (on|off) microphone|^(un)?mute\b|(un)?mute microphone/i);
    if (!b) return { ok: false, err: "no microphone button" };
    const isOn = !/turn on|unmute/.test(low(label(b)));
    if (isOn !== on) await clickBtn(b);
    return { ok: true, mic: on ? "on" : "off" };
  };
  J.meetJoin = async (guestName) => {                                 // pre-join screen: mic on, camera off, join
    const st = J.callState();
    if (st && st.phase === "in_call") return { ok: true, state: "already in the meeting" };
    const mic = btn(/turn on microphone/i); if (mic) { await clickBtn(mic); await sleep(250); }
    const cam = btn(/turn off camera/i); if (cam) { await clickBtn(cam); await sleep(250); }
    const name = deep("input[type=text]").filter(vis).find((i) => /name/i.test(label(i) || i.placeholder || ""));
    if (name && !name.value && guestName) await typeInto(name, guestName, false);
    const join = btn(/^(join now|ask to join|switch here|join anyway)/i);
    if (!join) return { ok: false, err: "no Join button yet" };
    const asked = /ask to join/i.test(label(join));
    await clickBtn(join);
    return { ok: true, state: asked ? "asked to join; waiting for someone to let me in" : "joining" };
  };
  J.has = (spec) => { const f = J.find(spec); return f.el ? describe(f.el) : null; };
  J.history = (n) => { setTimeout(() => history.go(n), 0); return true; };    // not skipped like chrome.tabs.goBack is
  J.setFrame = (id) => { J.fid = id; return true; };
})();
