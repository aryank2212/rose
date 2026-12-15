"""Google sign-in for Calendar and Gmail.

``python kit_cli.py google-login`` opens Google's sign-in page in your browser, catches the
answer on a short-lived page at 127.0.0.1 (never reachable from outside your
computer) and keeps only the refresh token in secrets.env. You make the OAuth
client yourself in Google Cloud ("Desktop app" type) and put its ID and
secret in secrets.env as GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.

Scopes: Calendar events (read and change) and Gmail modify (read, label,
archive and save drafts). Rose has no code that sends mail.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import secrets as pysecrets
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import httpx

from . import paths

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.modify",
)


class GoogleNotSetUp(RuntimeError):
    pass


def save_secret(name: str, value: str, path: Path | None = None) -> None:
    """Set one NAME=value line in secrets.env, keeping every other line, and
    keep the file readable only by you."""
    path = path or paths.secrets_file()
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, found = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == name:
            out.append(f"{name}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(pysecrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def login(client_id: str, client_secret: str, timeout: float = 300) -> str:
    """Run the browser sign-in and return the refresh token."""
    verifier, challenge = pkce_pair()
    state = pysecrets.token_urlsafe(16)
    got: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if q.get("state") == state:
                got.update(q)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Rose is signed in. You can close this tab." if "code" in got else "Sign-in didn't finish."
            self.wfile.write(f"<p style='font-family:sans-serif'>{msg}</p>".encode())

        def log_message(self, *_a: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("Opening Google's sign-in page. If it doesn't open, paste this into your browser:\n" + url)
    webbrowser.open(url)
    end = time.time() + timeout
    while "code" not in got and "error" not in got and time.time() < end:
        time.sleep(0.3)
    server.shutdown()
    if "code" not in got:
        raise GoogleNotSetUp(got.get("error", "Sign-in timed out."))
    r = httpx.post(TOKEN_URL, data={
        "client_id": client_id, "client_secret": client_secret, "code": got["code"],
        "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect,
    }, timeout=20)
    r.raise_for_status()
    token = r.json().get("refresh_token")
    if not token:
        raise GoogleNotSetUp("Google didn't return a refresh token. Remove Rose's access in your Google account and try again.")
    return token


class Google:
    """A tiny Google API client that refreshes its own access token."""

    def __init__(self, settings) -> None:  # noqa: ANN001
        self.settings = settings
        self._token = ""
        self._expires = 0.0

    def ready(self) -> bool:
        s = self.settings
        return all(s.secret(n) for n in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"))

    async def token(self) -> str:
        if not self.ready():
            raise GoogleNotSetUp("Google isn't set up. Run: python kit_cli.py google-login in Rose's assistant folder")
        if self._token and time.time() < self._expires - 60:
            return self._token
        s = self.settings
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(TOKEN_URL, data={
                "client_id": s.secret("GOOGLE_CLIENT_ID"), "client_secret": s.secret("GOOGLE_CLIENT_SECRET"),
                "refresh_token": s.secret("GOOGLE_REFRESH_TOKEN"), "grant_type": "refresh_token"})
        if r.status_code >= 300:
            raise GoogleNotSetUp("Google refused the saved sign-in. Run: python kit_cli.py google-login in Rose's assistant folder")
        data = r.json()
        self._token = data["access_token"]
        self._expires = time.time() + float(data.get("expires_in", 3600))
        return self._token

    async def request(self, method: str, url: str, **kw: Any) -> Any:
        headers = {"Authorization": f"Bearer {await self.token()}"}
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.request(method, url, headers=headers, **kw)
        r.raise_for_status()
        return r.json() if r.content else {}
