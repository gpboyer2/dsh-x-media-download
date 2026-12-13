"""discover：列出可用的 GraphQL query id。

@module xmalib.commands.discover
"""

from __future__ import annotations

import json
import re
import urllib.parse

from ..const import UA
from ..errors import XmaError
from ..net import resolve_auth


def cmd_discover(args) -> int:
    """Best effort: pull query ids out of the client-web bundles the page loads."""
    auth = resolve_auth(args)
    cookie, _ct0 = auth
    try:
        req = urllib.request.Request(f"https://x.com/{args.handle or 'x'}/all",
                                     headers={"user-agent": UA, "cookie": cookie,
                                              "accept": "text/html"})
        with urllib.request.urlopen(req, timeout=40) as resp:
            html = resp.read().decode("utf-8", "ignore")
    except Exception as exc:
        raise XmaError(f"could not load the profile page: {exc}") from exc
    scripts = sorted(set(re.findall(r"https://abs\.twimg\.com/[^\"']*?\.js", html)))
    found = {}
    for url in scripts:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": UA}),
                                        timeout=40) as resp:
                text = resp.read().decode("utf-8", "ignore")
        except Exception:
            continue
        for op, qid in re.findall(r'queryId:"([^"]+)",operationName:"([A-Za-z0-9_]+)"', text):
            found.setdefault(qid, op)
    table = {op: qid for qid, op in found.items()}
    print(json.dumps({"scripts": len(scripts), "found": table}, ensure_ascii=False, indent=2))
    if not table:
        raise XmaError(
            "no query ids found in the page bundles — X serves them from the hydrated "
            "client only. Copy them from DevTools → Network (filter: graphql), then set "
            "XMA_QUERY_IDS='{\"UserTweets\":\"...\"}'"
        )
    return 0
