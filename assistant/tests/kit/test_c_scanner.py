"""Link and file scanner: heuristics, abuse.ch answers (mocked), hash-only lookups."""

from __future__ import annotations

import hashlib
from pathlib import Path

from rosekit.core.context import Context
from rosekit.core.settings import Settings
from rosekit.skills import link_scanner as ls


def test_clean_links_score_zero():
    for url in ("https://github.com/x/y", "https://accounts.google.com/signin", "https://www.onlinesbi.sbi/",
                "https://mail.google.co.in/"):
        assert ls.url_risk(url) == (0, []), url


def test_risky_link_signs():
    score, reasons = ls.url_risk("http://paypal.com.account-verify.example.xyz/login")
    assert score >= 3 and "says paypal" in reasons[0]
    assert any(".xyz" in r for r in reasons) and any("plain http" in r for r in reasons)
    assert ls.url_risk("https://user@evil.example/")[1][0].startswith("an @ sign")
    assert any("IP address" in r for r in ls.url_risk("http://192.0.2.4/a.exe")[1])
    assert any("punycode" in r for r in ls.url_risk("https://xn--pple-43d.com/")[1])
    score, reasons = ls.url_risk("https://аpple.com/")  # Cyrillic a
    assert score >= 3 and "mixes alphabets" in reasons[0]
    assert any("subdomains" in r for r in ls.url_risk("https://a.b.c.d.example.com/")[1])
    assert any("shortened" in r for r in ls.url_risk("https://bit.ly/abc")[1])
    assert any("port" in r for r in ls.url_risk("https://example.com:8443/")[1])


def test_for_lookup_drops_query_unless_allowed():
    assert ls.for_lookup("https://x.example/reset?token=SECRET#a") == "https://x.example/reset"
    assert ls.for_lookup("x.example/p?q=1", keep_query=True) == "http://x.example/p?q=1"


def test_verdict_parsers():
    assert ls.urlhaus_verdict({"query_status": "no_results"}) is None
    bad = ls.urlhaus_verdict({"query_status": "ok", "threat": "malware_download", "url_status": "online",
                              "tags": ["elf", "mozi"]})
    assert "malware download" in bad and "online" in bad
    assert ls.bazaar_verdict({"query_status": "hash_not_found"}) is None
    assert "AgentTesla" in ls.bazaar_verdict({"query_status": "ok", "data": [{"signature": "AgentTesla"}]})


def test_file_risk(tmp_path: Path):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    f = dl / "invoice.pdf.exe"
    f.write_bytes(b"MZ")
    score, reasons = ls.file_risk(f, dl)
    assert score >= 4 and "pretends to be a .pdf" in reasons[0]
    assert any("Downloads" in r for r in reasons)
    assert ls.file_risk(tmp_path / "notes.txt", dl) == (0, [])
    assert ls.file_risk(tmp_path / "photo‮gnp.exe", dl)[0] >= 3


def test_answer_wording():
    assert ls.answer("URLhaus lists it", 0, [], 3).startswith("Known bad")
    assert ls.answer(None, 4, ["a", "b", "c"], 3) == "It looks risky because a and b."
    assert ls.answer(None, 0, [], 3).startswith("Nothing known against it")


async def test_scan_link_sends_only_stripped_url_with_key(monkeypatch):
    monkeypatch.setenv("ABUSECH_AUTH_KEY", "test-key-not-real")
    ctx = Context(settings=Settings.load())
    skill = ls.LinkScanner(ctx)
    sent = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"query_status": "ok", "threat": "malware_download", "url_status": "online"}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, data=None, headers=None):
            sent.append((url, data, headers))
            return FakeResp()

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    said = await skill.scan_link("https://bad.example/payload.bin?session=abc")
    assert said.startswith("Known bad")
    url, data, headers = sent[0]
    assert url == ls.URLHAUS and data == {"url": "https://bad.example/payload.bin"}
    assert headers["Auth-Key"] == "test-key-not-real"


async def test_scan_link_without_key_says_so(monkeypatch):
    monkeypatch.delenv("ABUSECH_AUTH_KEY", raising=False)
    ctx = Context(settings=Settings.load())
    skill = ls.LinkScanner(ctx)

    async def refused(url, data):
        return 401, {}

    monkeypatch.setattr(skill, "_post", refused)
    said = await skill.scan_link("https://example.com/")
    assert "Nothing known against it" in said and "ABUSECH_AUTH_KEY" in said


async def test_scan_file_sends_hash_never_bytes(monkeypatch, tmp_path: Path):
    ctx = Context(settings=Settings.load())
    skill = ls.LinkScanner(ctx)
    f = tmp_path / "setup.exe"
    content = b"not really a program"
    f.write_bytes(content)
    sent = []

    async def fake_post(url, data):
        sent.append((url, data))
        return 200, {"query_status": "hash_not_found"}

    monkeypatch.setattr(skill, "_post", fake_post)
    said = await skill.scan_file(str(f))
    assert said.startswith("Nothing known against it")
    assert sent == [(ls.BAZAAR, {"query": "get_info", "hash": hashlib.sha256(content).hexdigest()})]
    assert "can't find" in await skill.scan_file(str(tmp_path / "nope.bin"))
    assert "folder" in await skill.scan_file(str(tmp_path))


async def test_offline_setting_skips_network(monkeypatch):
    ctx = Context(settings=Settings.load())
    ctx.settings.set("scanner", "online", False)
    skill = ls.LinkScanner(ctx)

    async def boom(url, data):
        raise AssertionError("no network when offline")

    monkeypatch.setattr(skill, "_post", boom)
    said = await skill.scan_link("http://192.0.2.4:8080/a.exe")
    assert said.startswith("It looks risky because")
