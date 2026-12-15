"""Price watch: "watch the price of this, tell me when it's under 2000".

Rose reads the product page once a day (at price.check_hour) and tells you
when the price drops, or reaches your target. The price is read with plain
pattern rules: JSON-LD offers, the product price meta tags, itemprop=price,
then common Amazon.in and Flipkart patterns as a last resort.

Rose never buys anything: she never adds to a cart, never logs in and never
checks out. Page text is untrusted data; only the price and a short name are
taken from it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import time
from datetime import date, datetime
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlparse

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.textio import JsonFile
from ..core.tools import tool

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
MAX_PAGE = 4_000_000
MAX_REDIRECTS = 5
NOT_PUBLIC = "I only watch prices on public shop pages."
NEVER_BUY = "I never buy, add to cart or log in anywhere; I only watch the price."

_AMOUNT = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")


# -- pure parts ---------------------------------------------------------------------------------
def parse_amount(text: Any) -> float | None:
    """'₹1,29,999.00' -> 129999.0. None when there is no positive number."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text) if text > 0 else None
    s = unescape(str(text)).replace(" ", " ")
    m = _AMOUNT.search(s)
    if not m:
        return None
    try:
        value = float(m.group(0).replace(",", ""))
    except ValueError:
        return None
    return value if value > 0 else None


def _walk_offers(node: Any, found: list[tuple[float, str | None]]) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_offers(item, found)
        return
    if not isinstance(node, dict):
        return
    kind = node.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    if any(str(k).lower() in ("offer", "aggregateoffer") for k in kinds) or "price" in node or "lowPrice" in node:
        for key in ("price", "lowPrice"):
            value = parse_amount(node.get(key))
            if value:
                found.append((value, node.get("priceCurrency")))
                break
        spec = node.get("priceSpecification")
        if spec:
            _walk_offers(spec, found)
    for key in ("offers", "@graph", "mainEntity", "itemOffered"):
        if key in node:
            _walk_offers(node[key], found)


def price_from_jsonld(page: str) -> tuple[float, str | None] | None:
    for m in re.finditer(r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", page,
                         re.IGNORECASE | re.DOTALL):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            try:
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", raw))
            except json.JSONDecodeError:
                continue
        found: list[tuple[float, str | None]] = []
        _walk_offers(data, found)
        if found:
            return found[0]
    return None


def _meta(page: str, names: tuple[str, ...]) -> str | None:
    for tag in re.findall(r"<meta\b[^>]*>", page, re.IGNORECASE):
        key = re.search(r"(?:property|name|itemprop)\s*=\s*[\"']([^\"']+)[\"']", tag, re.IGNORECASE)
        if key and key.group(1).lower() in names:
            content = re.search(r"content\s*=\s*[\"']([^\"']*)[\"']", tag, re.IGNORECASE)
            if content:
                return content.group(1)
    return None


def price_from_meta(page: str) -> tuple[float, str | None] | None:
    value = parse_amount(_meta(page, ("product:price:amount", "og:price:amount", "og:price")))
    if value is None:
        return None
    return value, _meta(page, ("product:price:currency", "og:price:currency"))


def price_from_itemprop(page: str) -> tuple[float, str | None] | None:
    m = re.search(r"<[^>]+itemprop\s*=\s*[\"']price[\"'][^>]*>", page, re.IGNORECASE)
    if not m:
        return None
    tag = m.group(0)
    content = re.search(r"content\s*=\s*[\"']([^\"']+)[\"']", tag, re.IGNORECASE)
    value = parse_amount(content.group(1)) if content else None
    if value is None:
        after = page[m.end():m.end() + 200]
        text = re.sub(r"<[^>]+>", " ", after.split("</", 1)[0])
        value = parse_amount(text)
    if value is None:
        return None
    cur = re.search(r"itemprop\s*=\s*[\"']priceCurrency[\"'][^>]*content\s*=\s*[\"']([A-Z]{3})", page)
    return value, cur.group(1) if cur else None


_SHOP_PATTERNS = (
    # Amazon: the screen-reader price, then the big whole-number part.
    r'class="a-offscreen"[^>]*>\s*(₹\s?[\d,]+(?:\.\d{1,2})?)',
    r'class="a-price-whole"[^>]*>\s*([\d,]+)',
    r'id="priceblock_(?:ourprice|dealprice)"[^>]*>\s*(₹\s?[\d,]+(?:\.\d{1,2})?)',
    # Flipkart: the selling price block.
    r'class="(?:Nx9bqj[^"]*|_30jeq3[^"]*|_16Jk6d)"[^>]*>\s*(₹\s?[\d,]+(?:\.\d{1,2})?)',
)


def price_from_patterns(page: str) -> tuple[float, str | None] | None:
    for pattern in _SHOP_PATTERNS:
        m = re.search(pattern, page)
        if m:
            value = parse_amount(m.group(1))
            if value:
                return value, "INR"
    m = re.search(r"(?:₹|&#8377;|Rs\.?|INR)\s?([\d,]+(?:\.\d{1,2})?)", page)
    if m:
        value = parse_amount(m.group(1))
        if value:
            return value, "INR"
    return None


def extract_price(page: str) -> tuple[float, str | None, str] | None:
    """(price, currency or None, which rule found it), trying the reliable rules first."""
    for name, fn in (("json-ld", price_from_jsonld), ("meta", price_from_meta),
                     ("itemprop", price_from_itemprop), ("pattern", price_from_patterns)):
        try:
            got = fn(page)
        except Exception:  # noqa: BLE001 - odd pages must not break the watch
            got = None
        if got:
            return got[0], (got[1] or None), name
    return None


def page_title(page: str, words: int = 8) -> str:
    """A short, plain name for the product (page text is data, so keep it small and tidy)."""
    title = _meta(page, ("og:title",)) or ""
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.IGNORECASE | re.DOTALL)
        title = m.group(1) if m else ""
    title = re.split(r"\s[|:]\s|\s-\s(?:Buy|Amazon|Flipkart)", unescape(title))[0]
    title = re.sub(r"[^\w\s.,&'()+-]", " ", title)
    return " ".join(title.split()[:words]) or "that item"


def check_url(url: str) -> str | None:
    """An error message when the link isn't a public http(s) page, else None."""
    p = urlparse((url or "").strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        return "That doesn't look like a web link."
    host = p.hostname.lower()
    if host == "localhost" or host.endswith((".local", ".internal", ".lan")):
        return "I only watch prices on public shop pages."
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    if ip_blocked(ip):
        return NOT_PUBLIC
    return None


def ip_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for addresses that aren't on the public internet."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
            or ip.is_unspecified)


class NotPublic(Exception):
    """The link (or a redirect) leads to a private, local or unknown address."""


async def public_url_problem(url: str, resolver=None) -> str | None:  # noqa: ANN001
    """check_url, plus: the host name must resolve only to public addresses.
    ``resolver(host, port)`` returns getaddrinfo-style tuples (for tests)."""
    problem = check_url(url)
    if problem:
        return problem
    p = urlparse(url.strip())
    host = p.hostname or ""
    try:
        ipaddress.ip_address(host)
        return None  # a literal address was already checked
    except ValueError:
        pass
    port = p.port or (443 if p.scheme == "https" else 80)
    if resolver is None:
        loop = asyncio.get_running_loop()

        async def resolver(h: str, prt: int):  # noqa: ANN202
            return await loop.getaddrinfo(h, prt, type=socket.SOCK_STREAM)
    try:
        infos = await resolver(host, port)
    except (OSError, UnicodeError):
        return "I couldn't find that shop's site."
    if not infos:
        return "I couldn't find that shop's site."
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
        except (ValueError, IndexError, TypeError):
            return NOT_PUBLIC
        if ip_blocked(ip):
            return NOT_PUBLIC
    return None


def parse_target(target: Any) -> float | None:
    if target in (None, "", 0):
        return None
    return parse_amount(target)


def decide_alert(previous: float | None, now: float, target: float | None) -> str | None:
    """'target' when at or below the target, 'drop' when lower than last time, else None."""
    if target is not None and now <= target:
        return "target"
    if previous is not None and now < previous - 0.005:
        return "drop"
    return None


def say_price(value: float, currency: str | None) -> str:
    amount = f"{value:,.2f}".rstrip("0").rstrip(".")
    cur = (currency or "INR").upper()
    names = {"INR": "rupees", "USD": "dollars", "EUR": "euros", "GBP": "pounds"}
    return f"{amount} {names.get(cur, cur)}"


def due_today(now: datetime, check_hour: int, last_day: str) -> bool:
    return now.hour >= check_hour and last_day != now.date().isoformat()


# -- the skill ----------------------------------------------------------------------------------
class PriceWatch(Skill):
    name = "price_watch"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.file = JsonFile(data_dir() / "price_watch.json", {"items": [], "last_day": ""})
        self.loop_task: asyncio.Task | None = None
        self._resolver = None  # tests swap in a fake getaddrinfo

    async def start(self) -> None:
        self.loop_task = self.ctx.task(self._daily())

    async def stop(self) -> None:
        if self.loop_task:
            self.loop_task.cancel()

    async def _fetch(self, url: str) -> str:
        import httpx  # noqa: PLC0415

        timeout = float(self.ctx.settings.get("price", "timeout"))
        headers = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
                   "Accept-Language": "en-IN,en;q=0.9"}
        # Redirects are followed by hand so each new address is checked before it is opened.
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=headers) as client:
            for _ in range(MAX_REDIRECTS + 1):
                problem = await public_url_problem(url, self._resolver)
                if problem:
                    raise NotPublic(problem)
                r = await client.get(url)
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(str(r.url), r.headers["location"])
                    continue
                r.raise_for_status()
                if len(r.content) > MAX_PAGE:
                    raise RuntimeError("page too big")
                return r.text
            raise RuntimeError("too many redirects")

    async def _read(self, url: str) -> tuple[float, str | None, str] | None:
        page = await self._fetch(url)
        got = extract_price(page)
        if got is None:
            return None
        return got[0], got[1], page_title(page)

    @tool("watch_price", "Watch a product page's price and tell the owner when it drops or reaches a target. "
                         "Rose never buys, adds to cart or logs in; if asked to buy, say so.",
          {"url": {"type": "string", "description": "Link to the product page."},
           "target": {"type": "number", "description": "Alert when the price is at or below this (optional)."}},
          ["url"])
    async def watch_price(self, url: str, target: float | None = None) -> str:
        url = (url or "").strip()
        problem = check_url(url)
        if problem:
            return problem
        data = self.file.load()
        if any(i["url"] == url for i in data["items"]):
            return "I'm already watching that one."
        try:
            got = await self._read(url)
        except NotPublic as exc:
            return str(exc)
        except Exception:  # noqa: BLE001
            return "I couldn't open that page right now. The shop may be blocking me; try again later."
        if got is None:
            return "I opened the page but couldn't find a price on it."
        price, currency, title = got
        goal = parse_target(target)
        data["items"].append({"url": url, "name": title, "price": price, "low": price, "currency": currency or "INR",
                              "target": goal, "added": date.today().isoformat(), "checked": time.time()})
        self.file.save(data)
        line = f"Watching {title} at {say_price(price, currency)}."
        if goal:
            line += f" I'll tell you when it's {say_price(goal, currency)} or less."
        else:
            line += " I'll tell you when it drops."
        return line + " I never buy anything myself."

    @tool("price_watch_list", "List the prices Rose is watching.")
    async def price_watch_list(self) -> str:
        items = self.file.load()["items"]
        if not items:
            return "I'm not watching any prices."
        lines = [f"{n}. {i['name']}: {say_price(i['price'], i.get('currency'))}"
                 + (f", target {say_price(i['target'], i.get('currency'))}" if i.get("target") else "")
                 for n, i in enumerate(items, 1)]
        self.ctx.show("prices", "\n".join(lines))
        if len(items) == 1:
            return f"Just one: {lines[0][3:]}."
        return f"I'm watching {len(items)} prices. They're on your screen; the first is {lines[0][3:]}."

    @tool("unwatch_price", "Stop watching a price (number from the price watch list).",
          {"index": {"type": "integer", "description": "Number in the list, starting at 1."}}, ["index"])
    async def unwatch_price(self, index: int) -> str:
        data = self.file.load()
        try:
            n = int(index)
        except (TypeError, ValueError):
            return "Tell me the number from the list."
        if not 1 <= n <= len(data["items"]):
            return "There's no watch with that number." if data["items"] else "I'm not watching any prices."
        item = data["items"].pop(n - 1)
        self.file.save(data)
        return f"Stopped watching {item['name']}."

    async def check_all(self) -> list[str]:
        """Check every watched page once. Returns the alert lines (also sent as notices)."""
        data = self.file.load()
        alerts = []
        for item in data["items"]:
            try:
                got = await self._read(item["url"])
            except Exception:  # noqa: BLE001
                continue
            if got is None:
                continue
            price, currency, _ = got
            cur = currency or item.get("currency")
            target = item.get("target")
            kind = decide_alert(item.get("price"), price, target)
            if kind == "target":
                told = item.get("target_alerted")
                if told is not None and price >= float(told) - 0.005:
                    kind = None  # already told at this price; only a further drop counts
                else:
                    item["target_alerted"] = price
            elif target is not None and price > target:
                item.pop("target_alerted", None)  # back above target: the next dip is news again
            if kind == "target":
                alerts.append(f"{item['name']} is now {say_price(price, cur)}, at or under your target.")
            elif kind == "drop":
                alerts.append(f"Price drop: {item['name']} went from {say_price(item['price'], cur)} "
                              f"to {say_price(price, cur)}.")
            item["price"], item["checked"] = price, time.time()
            item["low"] = min(float(item.get("low") or price), price)
        data["last_day"] = date.today().isoformat()
        self.file.save(data)
        for line in alerts:
            await self.ctx.notice(line + " I won't buy it; that's up to you.", priority="high", kind="price")
        return alerts

    async def _daily(self) -> None:
        await asyncio.sleep(60)
        while True:
            try:
                data = self.file.load()
                hour = int(self.ctx.settings.get("price", "check_hour"))
                if data["items"] and due_today(datetime.now(), hour, data.get("last_day", "")):
                    await self.check_all()
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(600)
