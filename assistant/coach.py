"""A practice coach: flashcards and DSA questions, asked by voice, coming back just before you'd forget them.

Cards are added by voice ("add a card: what is a heap? / a tree where each parent is smaller than its children") or
in bulk for a topic. "Quiz me" asks the next card that is due; you answer out loud, the model judges it and grades it
0-5, and the card comes back sooner or later (the SM-2 spaced-repetition schedule). Progress shows on the Analytics page.
"""
import datetime
import json
import time

import memory

DAY = 86400


def _db():
    db = memory._conn()
    db.execute("CREATE TABLE IF NOT EXISTS cards(id INTEGER PRIMARY KEY, deck TEXT, q TEXT, a TEXT, ease REAL, interval REAL, "
               "reps INTEGER, due REAL, created REAL, last REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY, card INTEGER, ts REAL, grade INTEGER)")
    return db


def add(question: str, answer: str, deck: str = "general") -> str:
    q, a = (question or "").strip()[:400], (answer or "").strip()[:800]
    if not q or not a:
        return "error: a card needs a question and an answer"
    with memory._lock:
        db = _db()
        if db.execute("SELECT 1 FROM cards WHERE lower(q)=lower(?)", (q,)).fetchone():
            return "That card is already in the deck."
        now = time.time()
        db.execute("INSERT INTO cards(deck,q,a,ease,interval,reps,due,created,last) VALUES (?,?,?,?,?,?,?,?,?)",
                   ((deck or "general").strip().lower()[:30], q, a, 2.5, 0, 0, now, now, 0))
        db.commit()
    return f"Added to {deck or 'general'}: {q[:60]}"


def add_many(cards: list[dict], deck: str) -> str:
    n = sum(1 for c in cards if isinstance(c, dict) and add(c.get("q", ""), c.get("a", ""), deck).startswith("Added"))
    return f"Added {n} card{'s' if n != 1 else ''} to {deck}."


def next_card(deck: str = "", now: float | None = None):
    now = now or time.time()
    with memory._lock:
        q = "SELECT * FROM cards WHERE due<=?" + (" AND deck=?" if deck else "") + " ORDER BY due LIMIT 1"
        return _db().execute(q, (now, deck.lower()) if deck else (now,)).fetchone()


def schedule(ease: float, interval: float, reps: int, grade: int) -> tuple[float, float, int]:
    """SM-2: (ease, interval in days, reps) after an answer graded 0-5."""
    grade = max(0, min(5, int(grade)))
    if grade < 3:
        return max(1.3, ease - 0.2), 1 / 144, 0                     # wrong: again in ten minutes, start over
    reps += 1
    interval = 1 if reps == 1 else 6 if reps == 2 else interval * ease
    ease = max(1.3, ease + 0.1 - (5 - grade) * (0.08 + (5 - grade) * 0.02))
    return ease, interval, reps


def grade(card_id: int, g: int, now: float | None = None) -> str:
    now = now or time.time()
    with memory._lock:
        db = _db()
        c = db.execute("SELECT * FROM cards WHERE id=?", (card_id,)).fetchone()
        if not c:
            return "error: no such card"
        ease, interval, reps = schedule(c["ease"], c["interval"], c["reps"], g)
        db.execute("UPDATE cards SET ease=?, interval=?, reps=?, due=?, last=? WHERE id=?",
                   (ease, interval, reps, now + interval * DAY, now, card_id))
        db.execute("INSERT INTO reviews(card,ts,grade) VALUES (?,?,?)", (card_id, now, int(g)))
        db.commit()
    when = "in ten minutes" if interval < 0.1 else "tomorrow" if interval < 1.5 else f"in {interval:.0f} days"
    return f"Graded {g}/5; it comes back {when}."


def quiz(deck: str = "") -> str:
    c = next_card(deck)
    if not c:
        n = stats()["due_tomorrow"]
        return "Nothing is due right now." + (f" {n} card{'s' if n != 1 else ''} tomorrow." if n else " Add cards with 'add a card'.")
    return (f"Card #{c['id']} ({c['deck']}): {c['q']}\n[The answer, for you to judge his reply, don't read it out first: {c['a']}] "
            f"Ask him the question, wait for his answer, judge it, tell him briefly how he did and the right answer if needed, "
            f"then call practice with action=grade, card={c['id']} and grade 0-5.")


def stats(now: float | None = None) -> dict:
    now = now or time.time()
    with memory._lock:
        db = _db()
        total = db.execute("SELECT count(*) FROM cards").fetchone()[0]
        due = db.execute("SELECT count(*) FROM cards WHERE due<=?", (now,)).fetchone()[0]
        tomorrow = db.execute("SELECT count(*) FROM cards WHERE due>? AND due<=?", (now, now + DAY)).fetchone()[0]
        learned = db.execute("SELECT count(*) FROM cards WHERE reps>=3").fetchone()[0]
        week = db.execute("SELECT grade FROM reviews WHERE ts>=?", (now - 7 * DAY,)).fetchall()
        days = {datetime.date.fromtimestamp(r[0]).isoformat() for r in db.execute("SELECT ts FROM reviews WHERE ts>=?", (now - 60 * DAY,))}
    streak, d = 0, datetime.date.fromtimestamp(now)
    while d.isoformat() in days:
        streak += 1
        d -= datetime.timedelta(days=1)
    right = sum(1 for (g,) in week if g >= 3)
    return {"cards": total, "due": due, "due_tomorrow": tomorrow, "learned": learned, "reviews_week": len(week),
            "right_week": round(100 * right / len(week)) if week else None, "streak": streak}


def stats_text() -> str:
    s = stats()
    if not s["cards"]:
        return "No cards yet. Say 'add a card' or 'make me ten cards on binary trees'."
    return (f"{s['cards']} cards, {s['learned']} learned, {s['due']} due now. This week {s['reviews_week']} answered"
            + (f", {s['right_week']}% right" if s["right_week"] is not None else "") + f"; streak {s['streak']} day{'s' if s['streak'] != 1 else ''}.")


def generate(client, models: list[str], topic: str, n: int = 10) -> list[dict]:
    """Cards on a topic written by Gemini (short questions, short answers)."""
    import privacy
    if client is None or privacy.offline():
        return []
    privacy.record("gemini-text", "cards")
    from google.genai import types
    cfg = types.GenerateContentConfig(response_mime_type="application/json", temperature=0.4)
    prompt = (f"Write {n} flashcards to practise {topic}: short questions answerable aloud in a sentence or two, with "
              'precise answers. JSON list only: [{"q": "...", "a": "..."}]')
    for m in models:
        try:
            r = client.models.generate_content(model=m, contents=prompt, config=cfg)
            data = json.loads(r.text or "[]")
            if isinstance(data, list) and data:
                return [c for c in data if isinstance(c, dict)][:n]
        except Exception:                                            # noqa: BLE001
            continue
    return []
