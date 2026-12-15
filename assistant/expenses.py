"""What you spend, from the payment and bank notifications that already reach the PC (UPI apps, bank SMS mirrored from
your phone): totals by month and merchant, and subscriptions about to renew.

Only notifications that clearly say money moved are read (an amount and debited/paid/spent). Card and account
numbers are never stored: only the amount, the merchant and the date. Kept in ROSE's memory database on this PC.
"""
import datetime
import re
import time

import memory

AMOUNT = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d{1,2})?)", re.I)
DEBIT = re.compile(r"\b(debited|spent|paid|sent|purchase|charged|withdrawn|txn of|payment of|auto-?debit|mandate)\b", re.I)
CREDIT = re.compile(r"\b(credited|received|refund(?:ed)?|cashback)\b", re.I)
MERCHANT = re.compile(r"\b(?:to|at|towards|for|via|on)\s+([A-Za-z][\w&.' -]{2,40}?)(?=\s+(?:on|via|using|ref|upi|txn|avl|a/c|ac|from|is|has|\d)|[.,;]|$)", re.I)
NOT_MONEY = re.compile(r"\b(otp|one time password|offer|cashback upto|win|loan|pre-approved|limit increase)\b", re.I)
SUBSCRIPTION_GAP = (25, 35)            # days between two payments to the same merchant for the same amount


def _db():
    db = memory._conn()
    db.execute("CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY, ts REAL, amount REAL, merchant TEXT, "
               "kind TEXT, source TEXT)")
    return db


def parse(text: str) -> dict | None:
    """{amount, merchant, kind} from a payment notification, or None if it isn't one."""
    t = re.sub(r"\s+", " ", text or "")
    if NOT_MONEY.search(t):
        return None
    m = AMOUNT.search(t)
    if not m:
        return None
    kind = "debit" if DEBIT.search(t) else "credit" if CREDIT.search(t) else None
    if not kind:
        return None
    try:
        amount = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    if not 0 < amount < 10_000_000:
        return None
    mer = ""
    for mm in MERCHANT.finditer(t):
        cand = mm.group(1).strip(" .'")
        if not re.search(r"\b(a/c|account|card|xx|\d{3,}|your|you|bank)\b", cand, re.I):
            mer = cand
            break
    return {"amount": amount, "merchant": (mer or "unknown")[:40].title(), "kind": kind}


def observe(app: str, title: str, body: str, when: float | None = None) -> bool:
    p = parse(f"{title}. {body}")
    if not p:
        return False
    with memory._lock:
        db = _db()
        now = when or time.time()
        dup = db.execute("SELECT 1 FROM expenses WHERE amount=? AND merchant=? AND abs(ts-?)<120", (p["amount"], p["merchant"], now)).fetchone()
        if dup:
            return False
        db.execute("INSERT INTO expenses(ts,amount,merchant,kind,source) VALUES (?,?,?,?,?)",
                   (now, p["amount"], p["merchant"], p["kind"], (app or "")[:30]))
        db.commit()
    return True


def rows(since: float = 0.0) -> list:
    with memory._lock:
        return _db().execute("SELECT * FROM expenses WHERE ts>=? ORDER BY ts", (since,)).fetchall()


def subscriptions(now: float | None = None) -> list[dict]:
    """Merchants paid the same amount about a month apart: {merchant, amount, next} (next renewal, epoch)."""
    now = now or time.time()
    by: dict[tuple, list[float]] = {}
    for r in rows(now - 400 * 86400):
        if r["kind"] == "debit":
            by.setdefault((r["merchant"], round(r["amount"])), []).append(r["ts"])
    out = []
    for (mer, amt), ts in by.items():
        ts.sort()
        gaps = [(b - a) / 86400 for a, b in zip(ts, ts[1:])]
        if gaps and all(SUBSCRIPTION_GAP[0] <= g <= SUBSCRIPTION_GAP[1] for g in gaps[-2:]):
            out.append({"merchant": mer, "amount": amt, "next": ts[-1] + sum(gaps[-2:]) / len(gaps[-2:]) * 86400})
    return sorted(out, key=lambda s: s["next"])


def summary(period: str = "this month", now: float | None = None) -> str:
    now = now or time.time()
    rng = memory.when_range(period, now) or (now - 30 * 86400, now + 1)
    rs = [r for r in rows(rng[0]) if r["ts"] < rng[1]]
    spent = [r for r in rs if r["kind"] == "debit"]
    if not rs:
        return f"No payments seen {period}. (I read payment and bank notifications that reach this PC.)"
    total = sum(r["amount"] for r in spent)
    by: dict[str, float] = {}
    for r in spent:
        by[r["merchant"]] = by.get(r["merchant"], 0) + r["amount"]
    top = ", ".join(f"{m} ₹{a:,.0f}" for m, a in sorted(by.items(), key=lambda kv: -kv[1])[:5])
    got = sum(r["amount"] for r in rs if r["kind"] == "credit")
    out = f"Spent ₹{total:,.0f} {period} in {len(spent)} payments" + (f"; received ₹{got:,.0f}" if got else "") + (f". Most: {top}." if top else ".")
    soon = [s for s in subscriptions(now) if now <= s["next"] <= now + 7 * 86400]
    if soon:
        out += " Renewing this week: " + ", ".join(f"{s['merchant']} ₹{s['amount']:,} on {datetime.date.fromtimestamp(s['next']):%a %-d %b}" for s in soon) + "."
    return out
