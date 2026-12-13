"""网络与鉴权：复用浏览器登录态，按 Bottom cursor 打 GraphQL。
@module xmalib.net"""

from __future__ import annotations


import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from .const import UA, BEARER, QUERY_IDS, FEATURES, FIELD_TOGGLES
from .errors import XmaError, RateLimited


def _find_ytdlp_python():
    """Another interpreter on this machine that can import yt_dlp, if any."""
    candidates = [sys.executable, "/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                  "/usr/bin/python3", "python3.13", "python3.12", "python3.11", "python3.9"]
    for candidate in candidates:
        if not candidate or candidate == sys.executable:
            continue
        try:
            proc = subprocess.run([candidate, "-c", "import yt_dlp"], capture_output=True, timeout=30)
        except Exception:
            continue
        if proc.returncode == 0:
            return candidate
    return None


def _cookies_via_helper(browser: str, profile: str | None):
    """Re-run this script under an interpreter that has yt-dlp (system python often does)."""
    helper = _find_ytdlp_python()
    if not helper:
        raise XmaError(
            "reading Chrome cookies needs yt-dlp, and no interpreter here has it:\n"
            f"  {sys.executable} -m pip install -U yt-dlp\n"
            "or pass --cookies-file with a Netscape cookies.txt export."
        )
    # 重新跑的是 CLI 入口，不是这个模块：net.py 用的是相对导入，单独执行会失败
    cli = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "xma.py")
    proc = subprocess.run([helper, cli, "--emit-cookies", browser, profile or ""],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise XmaError("cookie helper failed: " + (proc.stderr or proc.stdout).strip()[-400:])
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    return payload["cookie"], payload["ct0"]


def _cookies_from_browser(browser: str, profile: str | None):
    try:
        from yt_dlp.cookies import extract_cookies_from_browser  # type: ignore
    except ImportError:  # pragma: no cover - depends on the machine
        return _cookies_via_helper(browser, profile)
    jar = extract_cookies_from_browser(browser, profile=profile)
    pairs, values = [], {}
    for c in jar:
        domain = c.domain or ""
        if "x.com" not in domain and "twitter.com" not in domain:
            continue
        if c.name in values:
            continue
        values[c.name] = c.value
        pairs.append(f"{c.name}={c.value}")
    if "auth_token" not in values or "ct0" not in values:
        raise XmaError(
            f"no x.com auth_token/ct0 in browser profile [{browser}/{profile or 'default'}]; "
            "open x.com in that profile and log in, or pass --cookies-file."
        )
    return "; ".join(pairs), values["ct0"]


def _cookies_from_file(path: str):
    pairs, values = [], {}
    with open(os.path.expanduser(path), "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
                continue
            line = line[len("#HttpOnly_"):] if line.startswith("#HttpOnly_") else line
            fields = line.split("\t")
            if len(fields) < 7:
                continue
            values[fields[5]] = fields[6]
            pairs.append(f"{fields[5]}={fields[6]}")
    if "auth_token" not in values or "ct0" not in values:
        raise XmaError(f"{path} has no auth_token/ct0")
    return "; ".join(pairs), values["ct0"]


def resolve_auth(args):
    if getattr(args, "cookies_file", None):
        return _cookies_from_file(args.cookies_file)
    return _cookies_from_browser(getattr(args, "cookies_browser", "chrome"),
                                 getattr(args, "browser_profile", None))


def query_id(op: str) -> str:
    override = os.environ.get("XMA_QUERY_IDS")
    if override:
        try:
            table = json.loads(override)
        except ValueError:
            table = {}
        if table.get(op):
            return table[op]
    if op not in QUERY_IDS:
        raise XmaError(f"no query id for {op}; set XMA_QUERY_IDS")
    return QUERY_IDS[op]


def gql(op: str, variables: dict, auth, timeout: int = 40, extra_headers=None) -> dict:
    cookie, ct0 = auth
    params = {
        "variables": json.dumps(variables, separators=(",", ":")),
        "features": json.dumps(FEATURES, separators=(",", ":")),
        "fieldToggles": json.dumps(FIELD_TOGGLES, separators=(",", ":")),
    }
    url = f"https://x.com/i/api/graphql/{query_id(op)}/{op}?" + urllib.parse.urlencode(params)
    headers = {
        "user-agent": UA,
        "authorization": BEARER,
        "cookie": cookie,
        "x-csrf-token": ct0,
        "referer": "https://x.com/",
        "accept": "*/*",
    }
    headers.update(extra_headers or {})
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")[:300]
        if exc.code in (401, 403):
            raise XmaError(
                f"X session rejected the request (HTTP {exc.code}) — cookies expired or "
                f"the account is restricted. Re-login in Chrome and retry. Body: {body}"
            ) from exc
        if exc.code == 429:
            reset = (exc.headers or {}).get("x-rate-limit-reset")
            raise RateLimited(reset) from exc
        if exc.code == 404:
            raise XmaError(
                f"{op} returned 404: its query id is stale. Refresh the table with "
                f"`xma.py discover`, set XMA_QUERY_IDS, or copy the id from the "
                f"browser's Network tab. Body: {body}"
            ) from exc
        raise XmaError(f"{op} failed (HTTP {exc.code}): {body}") from exc
    except urllib.error.URLError as exc:
        raise XmaError(f"network error talking to x.com: {exc.reason}") from exc
