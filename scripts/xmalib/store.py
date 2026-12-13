"""状态与磁盘：原子 JSON、游标/已枚举推文、去重映射、日志。
@module xmalib.store"""

from __future__ import annotations

from .const import NAME_RE

import json
import os


def load_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_json(path: str, value) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False)
    os.replace(tmp, path)


def free_gb(path: str) -> float:
    """Free space of the volume holding `path`, even if the directory does not exist yet."""
    probe = os.path.abspath(path or os.path.expanduser("~"))
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    st = os.statvfs(probe or os.path.expanduser("~"))
    return st.f_bavail * st.f_frsize / 1e9


COUNTER_KEYS = ("files", "bytes", "skipped", "failed", "deduped", "since_rest")


def fresh_counters(previous: dict | None = None) -> dict:
    """每一轮下载的计数器从零开始；上一轮的数字只留在 download.json 的历史里。

    之前这些计数跨轮累加，设置页会把历史失败当成这次的失败，用户看不出这一轮到底成没成。
    """
    counters = {key: 0 for key in COUNTER_KEYS}
    counters["previous"] = {key: (previous or {}).get(key, 0) for key in ("files", "failed", "skipped")}
    return counters


def state_paths(state_dir: str):
    return {
        "dir": state_dir,
        "state": os.path.join(state_dir, "state.json"),
        "tweets": os.path.join(state_dir, "tweets.jsonl"),
        "failures": os.path.join(state_dir, "failures.jsonl"),
    }


def load_state(state_dir: str) -> dict:
    paths = state_paths(state_dir)
    return load_json(paths["state"], {
        "handle": None, "user_id": None, "cursor": None, "done": False,
        "pages": 0, "tweets": 0, "media": 0, "zero_streak": 0,
        "media_count": None, "statuses": None, "followers": None,
        "own_media_done": False, "rate_limited": 0,
    })


def read_tweets(state_dir: str):
    path = state_paths(state_dir)["tweets"]
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def append_tweets(state_dir: str, records) -> None:
    path = state_paths(state_dir)["tweets"]
    os.makedirs(state_dir, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def existing_pairs(dest: str):
    """(tweet_id, index) already on disk — the handle prefix is ignored on purpose.

    Authors rename themselves; the same media then shows up under a different
    `@handle_tweetId_index` name. Deduping by the pair keeps one copy.
    """
    pairs = set()
    if not os.path.isdir(dest):
        return pairs
    for fn in os.listdir(dest):
        if fn.startswith("._") or fn.endswith(".part"):
            continue
        m = NAME_RE.match(fn)
        if m:
            pairs.add((m.group(2), int(m.group(3))))
    return pairs


def _dedupe_file(state_dir: str) -> str:
    return os.path.join(state_dir, "dedupe.json")


def load_dedupe(state_dir: str) -> dict:
    return load_json(_dedupe_file(state_dir), {}) or {}


def save_dedupe(state_dir: str, mapping: dict) -> None:
    save_json(_dedupe_file(state_dir), mapping)


def log(msg: str) -> None:
    print(msg, flush=True)
