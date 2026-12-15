"""Expense tracker, kept only on this laptop.

Say "spent 250 on lunch", or let Rose pick up payment alerts that reach her
(UPI and card messages like "Rs 450 debited ... to SWIGGY"), or import a
bank statement CSV. Ask "how much did I spend on food this month?" for a
summary. Nothing here is ever sent anywhere, and Rose never pays for
anything.
"""

from __future__ import annotations

import csv
import re
import sqlite3
import time
from datetime import date, datetime
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool

CATEGORIES = {
    "food": ["swiggy", "zomato", "restaurant", "cafe", "coffee", "lunch", "dinner", "breakfast", "food", "pizza",
             "starbucks", "dominos", "blinkit", "zepto", "grocer", "bigbasket"],
    "travel": ["uber", "ola", "rapido", "metro", "irctc", "flight", "indigo", "petrol", "fuel", "cab", "bus"],
    "shopping": ["amazon", "flipkart", "myntra", "ajio", "meesho", "store"],
    "bills": ["electricity", "recharge", "airtel", "jio", "broadband", "rent", "bill", "wifi"],
    "subscriptions": ["netflix", "spotify", "prime", "youtube", "github", "openai", "hotstar", "subscription"],
    "tech": ["hardware", "ssd", "ram", "cloudflare", "domain", "server", "vps", "digitalocean", "aws"],
    "health": ["pharmacy", "medical", "apollo", "doctor", "gym"],
}
DEBIT = re.compile(r"(?i)(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)\s*(?:has been\s*)?(?:debited|spent|paid|sent)"
                   r"|(?:debited|spent|paid|sent)\s*(?:by|of|:)?\s*(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)")
PAYEE = re.compile(r"(?i)\b(?:to|at|towards|for)\s+([A-Za-z][\w&.\- ]{1,40}?)(?:\s+on\b|\s+ref\b|\s+via\b|\.|,|$)")


def category_for(text: str) -> str:
    t = text.lower()
    for cat, words in CATEGORIES.items():
        if any(w in t for w in words):
            return cat
    return "other"


def parse_payment(text: str) -> tuple[float, str] | None:
    """Amount and payee from a bank or UPI alert, or None."""
    m = DEBIT.search(text)
    if not m or re.search(r"(?i)\b(credited|received|refund)\b", text) and not re.search(r"(?i)debited", text):
        return None
    amount = float((m.group(1) or m.group(2)).replace(",", ""))
    p = PAYEE.search(text[m.end():]) or PAYEE.search(text)
    payee = p.group(1).strip() if p else "unknown"
    return amount, payee


class Expenses(Skill):
    name = "expenses"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.db: sqlite3.Connection | None = None
        self.off = None

    def _open(self) -> sqlite3.Connection:
        if self.db is None:
            self.db = sqlite3.connect(data_dir() / "expenses.sqlite3")
            self.db.execute("create table if not exists spent(at real, amount real, what text, category text, "
                            "source text, unique(at, amount, what))")
        return self.db

    async def start(self) -> None:
        self.off = self.ctx.bus.on("notice", self._on_notice)

    async def stop(self) -> None:
        if self.off:
            self.off()
        if self.db:
            self.db.close()
            self.db = None

    def add(self, amount: float, what: str, at: float | None = None, source: str = "voice", category: str = "") -> None:
        db = self._open()
        db.execute("insert or ignore into spent values (?,?,?,?,?)",
                   (at or time.time(), round(amount, 2), what, category or category_for(what), source))
        db.commit()

    async def _on_notice(self, event) -> None:  # noqa: ANN001
        if event.get("kind") == "message" and not re.search(r"(?i)bank|upi|card|pay|hdfc|sbi|icici|axis|kotak",
                                                              f"{event.get('sender', '')} {event.get('text', '')}"):
            return
        found = parse_payment(str(event.get("text", "")))
        if found:
            self.add(found[0], found[1], source="alert")

    def currency(self) -> str:
        return str(self.ctx.settings.get("expenses", "currency"))

    @tool("add_expense", "Log money the owner spent.", {"amount": {"type": "number"}, "what": {"type": "string"},
                                                        "category": {"type": "string"}}, ["amount", "what"])
    async def add_expense(self, amount: float, what: str, category: str = "") -> str:
        self.add(float(amount), what, category=category.lower())
        return f"Logged {self.currency()} {float(amount):g} for {what}, under {category or category_for(what)}."

    @tool("spending_summary", "How much the owner spent this month (or in a month like 2026-11), by category.",
          {"month": {"type": "string"}, "category": {"type": "string"}})
    async def spending_summary(self, month: str = "", category: str = "") -> str:
        start = datetime.strptime(month, "%Y-%m") if month else datetime(date.today().year, date.today().month, 1)
        end = datetime(start.year + (start.month == 12), start.month % 12 + 1, 1)
        rows = list(self._open().execute(
            "select category, sum(amount), count(*) from spent where at >= ? and at < ? group by category "
            "order by 2 desc", (start.timestamp(), end.timestamp())))
        if category:
            rows = [r for r in rows if r[0] == category.lower()]
        if not rows:
            return f"No spending logged for {start:%B}."
        cur = self.currency()
        total = sum(r[1] for r in rows)
        parts = ", ".join(f"{c} {cur} {a:,.0f}" for c, a, _ in rows[:5])
        self.ctx.show("money", "\n".join(f"{c}: {cur} {a:,.0f} ({n} items)" for c, a, n in rows))
        return f"In {start:%B} you've spent {cur} {total:,.0f}: {parts}."

    @tool("import_statement", "Import a bank statement CSV file into the expense tracker.",
          {"path": {"type": "string"}}, ["path"])
    async def import_statement(self, path: str) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return "I can't find that file."
        n = 0
        with p.open(newline="", encoding="utf-8-sig", errors="ignore") as f:
            for row in csv.DictReader(f):
                low = {k.lower().strip(): (v or "").strip() for k, v in row.items() if k}
                amt = next((low[k] for k in low if "debit" in k or "withdrawal" in k), "") or low.get("amount", "")
                try:
                    amount = float(amt.replace(",", "").replace("-", "")) if amt else 0.0
                except ValueError:
                    continue
                if amount <= 0:
                    continue
                what = next((low[k] for k in low if any(w in k for w in ("description", "narration", "details",
                                                                         "particulars", "remarks"))), "statement")
                when = next((low[k] for k in low if "date" in k), "")
                at = None
                for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%y", "%d %b %Y"):
                    try:
                        at = datetime.strptime(when, fmt).timestamp()
                        break
                    except ValueError:
                        pass
                self.add(amount, what[:80], at=at, source="statement")
                n += 1
        return f"Imported {n} payments from {p.name}."
