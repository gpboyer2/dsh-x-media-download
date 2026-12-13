"""harvest：用已打开页面上的帖子补齐 UserTweets 漏掉的部分。

@module xmalib.commands.harvest
"""

from __future__ import annotations

import json
import random
import time

from ..errors import XmaError
from ..model import tweet_record
from ..net import gql, resolve_auth
from ..store import (append_tweets, load_state, log, read_tweets, save_json, state_paths)
from ..shell import find_tab, run_js


PAGE_IDS_JS = """(function(){var out=[];var seen={};
document.querySelectorAll('article').forEach(function(a){
  var ls=a.querySelectorAll('a[href*="/status/"]');
  for(var i=0;i<ls.length;i++){var m=(ls[i].getAttribute('href')||'').match(/status\\/(\\d+)/);
    if(m){if(!seen[m[1]]){seen[m[1]]=1;out.push(m[1])}break}}
});
return JSON.stringify(out)})()"""


def harvest_from_tab(state_dir: str, dest: str, url_contains: str, auth, pace=(1.0, 2.0)) -> int:
    # 只认这个账号自己的页面：退回任意 X 页面会把别的账号的帖子串进本账号的枚举
    target = find_tab(url_contains)
    if not target:
        return -1
    window, tab = target.split(",")
    raw = run_js(window, tab, PAGE_IDS_JS)
    try:
        ids = json.loads(raw or "[]")
    except ValueError:
        ids = []
    if not ids:
        return 0
    seen = {r["tweet_id"] for r in read_tweets(state_dir)}
    added = []
    for tid in ids:
        if tid in seen:
            continue
        try:
            data = gql("TweetResultByRestId", {
                "tweetId": tid, "withCommunity": False,
                "includePromotedContent": False, "withVoice": False}, auth)
            rec = tweet_record(data["data"]["tweetResult"]["result"])
        except Exception as exc:  # 单条失败不影响整轮
            log(f"harvest skip {tid}: {exc}")
            continue
        if not rec:
            continue
        seen.add(rec["tweet_id"])
        rec["harvested"] = True
        added.append(rec)
        time.sleep(random.uniform(*pace))
    if added:
        append_tweets(state_dir, added)
        st = load_state(state_dir)
        st["tweets"] = len(seen)
        st["media"] = st.get("media", 0) + sum(len(r["media"]) for r in added)
        save_json(state_paths(state_dir)["state"], st)
    log(f"harvest: page_ids={len(ids)} new={len(added)}")
    return len(added)


def cmd_harvest(args) -> int:
    auth = resolve_auth(args)
    added = harvest_from_tab(args.state, args.dest, args.url_contains, auth)
    if added < 0:
        if args.allow_missing:
            print(json.dumps({"added": 0, "reason": "no-tab"}, ensure_ascii=False))
            return 0
        raise XmaError("没有找到已打开的 X 标签页；先打开该账号主页，或用 --allow-missing 跳过")
    print(json.dumps({"added": added}, ensure_ascii=False))
    return 0
