"""Link and file scanner: "is this link safe?", "check this file".

For a link Rose asks URLhaus (abuse.ch's list of malware links) and runs
her own quick checks: look-alike letters, a bare IP address, many
subdomains, odd endings like .zip or .top, an @ hiding the real site, plain
http. For a file she works out its SHA-256 fingerprint, asks MalwareBazaar
about that fingerprint, and checks the name (a .pdf.exe, a program sitting
in Downloads). The file itself is never uploaded; only its hash leaves the
computer. Without ``scanner.send_query`` the ?query part of a link (where
sign-in tokens live) is not sent either.

The answer is one of: known bad, looks risky because ..., or nothing known
against it. Nothing is deleted, moved or blocked.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from ..core.skills import Skill
from ..core.tools import tool

URLHAUS = "https://urlhaus-api.abuse.ch/v1/url/"
BAZAAR = "https://mb-api.abuse.ch/api/v1/"
SECRET = "ABUSECH_AUTH_KEY"

SUSPICIOUS_TLDS = {
    "zip", "mov", "xyz", "top", "tk", "ml", "ga", "cf", "gq", "click", "country", "kim", "work", "rest",
    "cam", "lol", "icu", "buzz", "monster", "cyou", "sbs", "quest", "loan", "win", "bid", "party", "review",
    "date", "racing", "download", "stream", "gdn", "support", "fit",
}
SHORTENERS = {
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "cutt.ly", "rebrand.ly",
    "shorturl.at", "rb.gy", "tiny.cc", "t.ly", "s.id", "v.gd", "bitly.com", "short.gy", "shorturl.gg",
    "lnkd.in", "qr.ae", "surl.li", "u.to", "clck.ru",
}
BRANDS = {
    "paypal", "google", "apple", "icloud", "microsoft", "office365", "outlook", "amazon", "netflix", "facebook",
    "instagram", "whatsapp", "sbi", "onlinesbi", "hdfc", "hdfcbank", "icici", "icicibank", "axisbank", "kotak",
    "paytm", "phonepe", "gpay", "airtel", "jio", "flipkart", "incometax", "uidai", "epfo", "irctc", "github",
}
# Second-level suffixes where the site name sits one label further left.
TWO_LEVEL = {"co.in", "net.in", "org.in", "gov.in", "ac.in", "edu.in", "nic.in", "firm.in", "gen.in", "ind.in",
             "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "co.jp", "com.br", "co.nz", "com.sg",
             "co.za", "com.cn", "com.mx"}

EXECUTABLE = {"exe", "msi", "bat", "cmd", "scr", "com", "pif", "ps1", "vbs", "vbe", "js", "jse", "wsf", "hta",
              "jar", "lnk", "cpl", "msc", "reg", "appimage", "run", "apk", "dmg", "iso", "img"}
DOCUMENTS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "rtf", "jpg", "jpeg", "png", "gif",
             "mp3", "mp4", "mkv", "avi", "zip", "rar", "csv", "odt", "html", "htm"}


# -- pure helpers: links ------------------------------------------------------------------------
def site_name(host: str) -> tuple[str, list[str]]:
    """(registrable site label, the labels to its left), e.g. ("evil", ["paypal", "com"])."""
    labels = [x for x in host.lower().strip(".").split(".") if x]
    if len(labels) < 2:
        return (labels[0] if labels else ""), []
    cut = 3 if ".".join(labels[-2:]) in TWO_LEVEL and len(labels) >= 3 else 2
    return labels[-cut], labels[:-cut]


def _scripts(text: str) -> set[str]:
    out = set()
    for ch in text:
        if ch.isalpha():
            name = unicodedata.name(ch, "")
            out.add(name.split(" ")[0] if name else "?")
    return out


def url_risk(url: str) -> tuple[int, list[str]]:
    """Local, offline checks. Returns (score, reasons), biggest reason first."""
    raw = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", raw, re.I):
        raw = "http://" + raw if "." in raw else raw
    found: list[tuple[int, str]] = []
    try:
        parts = urlsplit(raw)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return 3, ["the link is malformed"]
    if not host:
        return 0, []
    if "@" in parts.netloc:
        found.append((3, "an @ sign hides the real site, which is " + host))
    try:
        ipaddress.ip_address(host)
        found.append((2, "it points at a bare IP address instead of a site name"))
        is_ip = True
    except ValueError:
        is_ip = False
    if not is_ip:
        if "xn--" in host:
            found.append((2, "the site name uses punycode, which can fake look-alike letters"))
        if any(ord(c) > 127 for c in host):
            mixed = len(_scripts(host) - {"?"}) > 1
            found.append((3 if mixed else 2, "the site name mixes alphabets to look like another site" if mixed
                           else "the site name uses non-English letters that can imitate a real site"))
        site, left = site_name(host)
        tld = host.rsplit(".", 1)[-1]
        if tld in SUSPICIOUS_TLDS:
            found.append((2, f"it ends in .{tld}, an ending scammers use a lot"))
        if len(left) >= 3:
            found.append((1, f"it has {len(left)} subdomains stacked in front of the real site"))
        brands_left = [b for b in BRANDS if any(lab == b or lab.startswith(b + "-") or lab.endswith("-" + b)
                                                for lab in left)]
        if brands_left and site not in BRANDS:
            found.append((3, f"it says {brands_left[0]} but the real site is {site}"))
        elif site not in BRANDS and any(b in site and len(b) >= 4 for b in BRANDS) and \
                re.search(r"(login|secure|verify|account|update|kyc|support|help|bank|pay)", site):
            found.append((2, f"the site name {site} imitates a well-known brand"))
        if host in SHORTENERS:
            found.append((1, "it's a shortened link, which hides where it really goes"))
        if host.count("-") >= 3:
            found.append((1, "the site name has many dashes"))
    if parts.scheme == "http":
        found.append((1, "it uses plain http, not https"))
    if port and port not in (80, 443):
        found.append((1, f"it uses an unusual port, {port}"))
    if len(url) > 200:
        found.append((1, "the link is very long"))
    found.sort(key=lambda x: -x[0])
    return sum(w for w, _ in found), [r for _, r in found]


def for_lookup(url: str, keep_query: bool = False) -> str:
    """The link as sent to URLhaus: query and fragment dropped unless allowed."""
    url = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "http://" + url
    try:
        p = urlsplit(url)
    except ValueError:
        return url
    return urlunsplit((p.scheme, p.netloc, p.path, p.query if keep_query else "", ""))


def urlhaus_verdict(data: dict) -> str | None:
    """'known bad ...' text when URLhaus lists the link, else None."""
    if not isinstance(data, dict) or data.get("query_status") != "ok":
        return None
    threat = str(data.get("threat") or "malware").replace("_", " ")
    status = str(data.get("url_status") or "")
    tags = [str(t) for t in (data.get("tags") or [])][:3]
    bits = f"URLhaus lists it for {threat}"
    if tags:
        bits += f" ({', '.join(tags)})"
    if status:
        bits += f", and it was last seen {status}"
    return bits


# -- pure helpers: files ------------------------------------------------------------------------
def file_risk(path: Path, downloads: Path | None = None) -> tuple[int, list[str]]:
    name = path.name
    found: list[tuple[int, str]] = []
    if any(c in name for c in ("‮", "‭", "‏", "‎")):
        found.append((3, "its name has hidden direction characters that disguise the real extension"))
    exts = [e.lower() for e in name.split(".")[1:]]
    last = exts[-1] if exts else ""
    if len(exts) >= 2 and last in EXECUTABLE and exts[-2] in DOCUMENTS:
        found.append((3, f"it pretends to be a .{exts[-2]} but is really a .{last} program"))
    if re.search(r"\s{5,}\.\w+$", name):
        found.append((2, "its name has a long gap before the extension, which hides it"))
    if last in EXECUTABLE and downloads is not None:
        try:
            path.resolve().relative_to(downloads.resolve())
            found.append((1, f"it's a .{last} program sitting in Downloads"))
        except ValueError:
            pass
    found.sort(key=lambda x: -x[0])
    return sum(w for w, _ in found), [r for _, r in found]


def bazaar_verdict(data: dict) -> str | None:
    if not isinstance(data, dict) or data.get("query_status") != "ok":
        return None
    items = data.get("data") or [{}]
    first = items[0] if isinstance(items, list) and items else {}
    sig = first.get("signature") or ""
    ftype = first.get("file_type") or ""
    text = "MalwareBazaar knows this exact file as malware"
    if sig:
        text += f", {sig}"
    if ftype:
        text += f" ({ftype})"
    return text


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def downloads_dir() -> Path:
    try:
        from ..core import paths  # noqa: PLC0415

        fn = getattr(paths, "downloads_dir", None)
        if fn:
            return Path(fn())
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / "Downloads"


def answer(bad: str | None, score: int, reasons: list[str], threshold: int, note: str = "") -> str:
    if bad:
        return f"Known bad: {bad}. Don't open it."
    if score >= threshold and reasons:
        return f"It looks risky because {' and '.join(reasons[:2])}."
    tail = f" {note}" if note else ""
    minor = f" One small thing: {reasons[0]}." if reasons else ""
    return f"Nothing known against it.{minor}{tail}"


# -- the skill ----------------------------------------------------------------------------------
class LinkScanner(Skill):
    name = "link_scanner"
    description = "Checks links and files against abuse.ch and quick local heuristics. Uploads nothing but hashes."

    def _cfg(self, key: str):  # noqa: ANN202
        return self.ctx.settings.get("scanner", key)

    async def _post(self, url: str, data: dict) -> tuple[int, dict]:
        """POST a form to abuse.ch. Returns (http status, json or {})."""
        import httpx

        headers = {"User-Agent": "Rose/0.3 (link scanner)"}
        key = self.ctx.settings.secret(SECRET)
        if key:
            headers["Auth-Key"] = key
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(url, data=data, headers=headers)
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body if isinstance(body, dict) else {}

    async def _lookup(self, url: str, data: dict, verdict) -> tuple[str | None, str]:  # noqa: ANN001
        """(bad text or None, a note when the lookup couldn't run)."""
        if not self._cfg("online"):
            return None, "I only ran my own checks; online lookups are off in settings."
        try:
            status, body = await self._post(url, data)
        except Exception:  # noqa: BLE001 - offline, DNS, timeout
            return None, "I couldn't reach abuse.ch, so that's from my own checks only."
        if status in (401, 403):
            why = "the abuse.ch key was refused" if self.ctx.settings.secret(SECRET) else \
                "abuse.ch now wants a free Auth-Key, set as ABUSECH_AUTH_KEY"
            return None, f"I skipped the online check because {why}."
        if status >= 400:
            return None, "abuse.ch didn't answer properly, so that's from my own checks only."
        return verdict(body), ""

    @tool("scan_link", "Check whether a link is known malware or looks like phishing (URLhaus plus local "
                       "checks). Read-only.", {"url": {"type": "string", "description": "the link"}}, ["url"])
    async def scan_link(self, url: str) -> str:
        url = url.strip().strip("<>\"'")
        if not url or len(url) > 4000:
            return "Give me the link to check."
        score, reasons = url_risk(url)
        bad, note = await self._lookup(URLHAUS, {"url": for_lookup(url, bool(self._cfg("send_query")))},
                                       urlhaus_verdict)
        result = answer(bad, score, reasons, int(self._cfg("risk_threshold")), note)
        self.ctx.activity.record("scanner", f"link checked: {result}")
        return result

    @tool("scan_file", "Check a file on this computer: its SHA-256 against MalwareBazaar plus name checks "
                       "(double extensions, programs in Downloads). Only the hash is sent, never the file.",
          {"path": {"type": "string", "description": "path to the file"}}, ["path"])
    async def scan_file(self, path: str) -> str:
        p = Path(os.path.expanduser(path.strip().strip('"\''))).expanduser()
        if not p.exists():
            return f"I can't find {p.name or path}."
        if not p.is_file():
            return f"{p.name} is a folder, not a file. Give me one file to check."
        try:
            digest = await asyncio.to_thread(sha256_of, p)
        except OSError as exc:
            return f"I couldn't read {p.name}: {exc.strerror or exc}."
        score, reasons = file_risk(p, downloads_dir())
        bad, note = await self._lookup(BAZAAR, {"query": "get_info", "hash": digest}, bazaar_verdict)
        result = answer(bad, score, reasons, int(self._cfg("risk_threshold")), note)
        self.ctx.show("scanner", f"{p.name}\nSHA-256 {digest}\n{result}")
        self.ctx.activity.record("scanner", f"file {p.name} ({digest[:12]}): {result}")
        return result
