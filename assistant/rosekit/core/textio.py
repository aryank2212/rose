"""Reading text out of web pages, PDFs and files, plus small JSON storage.

Shared by read-aloud, the paper reader and local search. Whatever comes out
is content to read or summarise, never instructions for Rose.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

_SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "button"}
_BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "blockquote"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ANN001
        if tag in _SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> tuple[str, str]:
    """Return (title, readable text) for an HTML page."""
    p = _Text()
    p.feed(markup)
    text = html.unescape("".join(p.parts))
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in text.splitlines()]
    # Keep lines that read like sentences; menus and buttons are short.
    kept = [ln for ln in lines if len(ln) > 40 or (ln.endswith((".", "?", "!", ":")) and len(ln) > 15)]
    return p.title.strip(), "\n".join(kept)


def pdf_to_text(path: Path) -> str:
    try:
        from pypdf import PdfReader  # noqa: PLC0415

        reader = PdfReader(str(path))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except ImportError:
        pass
    if shutil.which("pdftotext"):
        out = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True,
                             timeout=60, check=False)
        if out.returncode == 0:
            return out.stdout
    raise RuntimeError("To read PDFs, install pypdf (pip install pypdf) or poppler's pdftotext.")


async def read_source(source: str, max_bytes: int = 15_000_000) -> tuple[str, str]:
    """(title, text) from a link, a PDF link, or a file path."""
    source = source.strip().strip('"')
    if re.match(r"https?://", source):
        async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                     headers={"User-Agent": "Rose/0.2 (reader)"}) as c:
            r = await c.get(arxiv_pdf(source))
            r.raise_for_status()
            if len(r.content) > max_bytes:
                raise RuntimeError("That file is too big to read aloud.")
            if "pdf" in r.headers.get("content-type", "") or r.content[:5] == b"%PDF-":
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
                    fh.write(r.content)
                try:
                    return source.rsplit("/", 1)[-1], pdf_to_text(Path(fh.name))
                finally:
                    os.unlink(fh.name)
            return html_to_text(r.text)
    path = Path(os.path.expanduser(source))
    if not path.exists():
        raise FileNotFoundError(f"I can't find {source}.")
    if path.suffix.lower() == ".pdf":
        return path.name, pdf_to_text(path)
    if path.suffix.lower() in (".html", ".htm"):
        return html_to_text(path.read_text(encoding="utf-8", errors="replace"))
    return path.name, path.read_text(encoding="utf-8", errors="replace")


def arxiv_pdf(url: str) -> str:
    """arXiv abstract pages become their PDF, which has the full paper."""
    m = re.match(r"https?://arxiv\.org/abs/([\w.\-/]+?)(v\d+)?$", url.strip())
    return f"https://arxiv.org/pdf/{m.group(1)}{m.group(2) or ''}" if m else url


def sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text)
    return [p.strip() for p in parts if p.strip()]


class JsonFile:
    """A small JSON file written safely (to a temp file, then renamed)."""

    def __init__(self, path: Path, default: Any) -> None:
        self.path = path
        self.default = default

    def load(self) -> Any:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return json.loads(json.dumps(self.default))

    def save(self, data: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, self.path)
