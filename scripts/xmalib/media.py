"""文件 I/O：下载、内容哈希、按字节去重。
@module xmalib.media"""

from __future__ import annotations

from .errors import XmaError

import hashlib
import os
import time
import urllib.request
from .const import NAME_RE, UA


def _md5(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def find_content_duplicates(dest: str):
    """Group files by (size, md5). Returns [(keep, [extra...])] with keep = oldest."""
    by_size = {}
    for fn in os.listdir(dest):
        if fn.startswith("._") or fn.endswith(".part") or not NAME_RE.match(fn):
            continue
        by_size.setdefault(os.path.getsize(os.path.join(dest, fn)), []).append(fn)
    groups = []
    for size, names in by_size.items():
        if len(names) < 2:
            continue
        by_hash = {}
        for fn in names:
            by_hash.setdefault(_md5(os.path.join(dest, fn)), []).append(fn)
        for names2 in by_hash.values():
            if len(names2) < 2:
                continue
            names2.sort(key=lambda f: os.stat(os.path.join(dest, f)).st_mtime)
            groups.append((names2[0], names2[1:]))
    return groups


def _find_same_content(dest: str, path: str):
    """Return an existing identical file (different name) or None."""
    size = os.path.getsize(path)
    digest = _md5(path)
    for fn in os.listdir(dest):
        if fn.startswith("._") or fn.endswith(".part") or not NAME_RE.match(fn):
            continue
        other = os.path.join(dest, fn)
        if os.path.abspath(other) == os.path.abspath(path):
            continue
        if os.path.getsize(other) != size:
            continue
        if _md5(other) == digest:
            return fn
    return None


TRANSIENT = ("EOF occurred", "timed out", "Connection reset", "Connection aborted",
             "IncompleteRead", "Remote end closed", "Temporary failure")


def _is_transient(exc: Exception) -> bool:
    """网络抖一下（EOF、超时、连接被掐）值得重试；403/404 不值得。"""
    text = f"{type(exc).__name__}: {exc}"
    if "HTTP Error 403" in text or "HTTP Error 404" in text:
        return False
    return any(mark in text for mark in TRANSIENT)


def download_one(url: str, path: str, retries: int = 3) -> int:
    for attempt in range(retries + 1):
        try:
            return _download_once(url, path)
        except Exception as exc:
            if attempt >= retries or not _is_transient(exc):
                raise
            time.sleep(2 * (attempt + 1))
    raise XmaError("unreachable")


def _download_once(url: str, path: str) -> int:
    part = path + ".part"
    req = urllib.request.Request(url, headers={"user-agent": UA, "accept": "*/*",
                                               "referer": "https://x.com/"})
    total = 0
    with urllib.request.urlopen(req, timeout=180) as resp, open(part, "wb") as fh:
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            fh.write(chunk)
            total += len(chunk)
        fh.flush()
        os.fsync(fh.fileno())
    if total == 0:
        os.remove(part)
        raise XmaError("empty response body")
    os.replace(part, path)
    return total
