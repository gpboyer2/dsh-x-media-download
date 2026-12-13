"""命令行入口：参数解析、--emit-cookies 内部模式、异常出口。

@module xmalib.cli
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .commands import (cmd_dedupe, cmd_discover, cmd_download, cmd_harvest, cmd_inject,
                       cmd_plan, cmd_records, cmd_verify)
from .errors import XmaError
from .net import _cookies_from_browser

def add_auth(p):
    p.add_argument("--cookies-browser", default="chrome", help="browser to read the session from")
    p.add_argument("--browser-profile", default=None, help="Chrome profile name, e.g. 'Default'")
    p.add_argument("--cookies-file", default=None, help="Netscape cookies.txt instead of a browser")


def build_parser():
    p = argparse.ArgumentParser(prog="xma", description="X media archive toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    plan = sub.add_parser("plan", help="enumerate the account and report what is missing")
    plan.add_argument("handle", help="handle, @handle, or https://x.com/<handle>/all")
    plan.add_argument("--state", default="~/.dsh/plugin-state/x-media-download",
                      help="state directory (never /tmp)")
    plan.add_argument("--dest", default="~/Downloads", help="download target directory")
    plan.add_argument("--scan", action="append", default=[],
                      help="extra directory to treat as already downloaded (repeatable)")
    plan.add_argument("--max-pages", type=int, default=0, help="0 = page to the bottom")
    plan.add_argument("--refresh", action="store_true", help="re-page from the newest even if done")
    plan.add_argument("--no-own-media", action="store_true", help="skip the /media timeline")
    add_auth(plan)
    plan.set_defaults(func=cmd_plan)

    dl = sub.add_parser("download", help="download everything still missing")
    dl.add_argument("--state", default="~/.dsh/plugin-state/x-media-download")
    dl.add_argument("--dest", required=True)
    dl.add_argument("--skip-ids", default=None,
                    help="file with tweet ids already downloaded elsewhere (one per line)")
    dl.add_argument("--retries", type=int, default=3)
    dl.add_argument("--rest-every", type=int, default=40)
    dl.add_argument("--min-free-gb", type=float, default=15.0)
    dl.add_argument("--dedupe-content", action="store_true",
                    help="相同内容的图片只保留一份，后来的推文指向已有文件")
    dl.set_defaults(func=cmd_download)

    rec = sub.add_parser("records", help="rebuild xmd_records_v1 from the files on disk")
    rec.add_argument("--dest", required=True)
    rec.add_argument("--out", default="~/.dsh/plugin-state/x-media-download/records.json")
    rec.add_argument("--state", default="~/.dsh/plugin-state/x-media-download")
    rec.set_defaults(func=cmd_records)

    hv = sub.add_parser("harvest", help="用已打开页面上的帖子补齐枚举漏掉的部分")
    hv.add_argument("--dest", required=True)
    hv.add_argument("--state", required=True)
    hv.add_argument("--url-contains", required=True)
    hv.add_argument("--allow-missing", action="store_true")
    add_auth(hv)
    hv.set_defaults(func=cmd_harvest)

    dd = sub.add_parser("dedupe", help="fold byte-identical files into the earliest copy")
    dd.add_argument("--dest", required=True)
    dd.add_argument("--state", default="~/.dsh/plugin-state/x-media-download")
    dd.add_argument("--apply", action="store_true", help="真的删（默认只报告）")
    dd.set_defaults(func=cmd_dedupe)

    ver = sub.add_parser("verify", help="spot-check downloaded media")
    ver.add_argument("--dest", required=True)
    ver.add_argument("--sample", type=int, default=16)
    ver.set_defaults(func=cmd_verify)

    inj = sub.add_parser("inject", help="write records into the open X tab (macOS)")
    inj.add_argument("--records", required=True)
    inj.add_argument("--url-contains", required=True, help="substring of the profile tab URL")
    inj.add_argument("--chunk", type=int, default=70)
    inj.add_argument("--allow-missing", action="store_true",
                     help="没有打开的 X 标签页时不报错，只回 injected=0（后台流水线用）")
    inj.set_defaults(func=cmd_inject)

    disc = sub.add_parser("discover", help="try to read current GraphQL query ids")
    disc.add_argument("handle", nargs="?", default=None)
    add_auth(disc)
    disc.set_defaults(func=cmd_discover)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 2 and argv[0] == "--emit-cookies":
        # internal: print the session as JSON so another interpreter can reuse it
        cookie, ct0 = _cookies_from_browser(argv[1], argv[2] or None)
        print(json.dumps({"cookie": cookie, "ct0": ct0}))
        return 0
    parser = build_parser()
    args = parser.parse_args(argv)
    for attr in ("state", "dest", "out", "records", "skip_ids"):
        if getattr(args, attr, None):
            setattr(args, attr, os.path.expanduser(getattr(args, attr)))
    try:
        return args.func(args)
    except XmaError as exc:
        print(f"xma: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("xma: interrupted", file=sys.stderr)
        return 130
