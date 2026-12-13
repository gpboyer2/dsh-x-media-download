"""verify：用 ffprobe / sips 抽查产物。

@module xmalib.commands.verify
"""

from __future__ import annotations

import json
import os
import random
import subprocess

from ..store import (log)


def cmd_verify(args) -> int:
    files = [f for f in os.listdir(args.dest) if not f.startswith("._") and not f.endswith(".part")]
    videos = [f for f in files if f.lower().endswith(".mp4")]
    images = [f for f in files if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))]
    bad = []

    def check_video(path):
        proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                               "format=duration:stream=codec_name,width,height",
                               "-of", "json", path], capture_output=True, text=True)
        if proc.returncode != 0:
            return False, proc.stderr.strip()[:160]
        data = json.loads(proc.stdout or "{}")
        duration = float((data.get("format") or {}).get("duration") or 0)
        stream = (data.get("streams") or [{}])[0]
        return duration > 0, f"{stream.get('codec_name')} {stream.get('width')}x{stream.get('height')} {duration:.1f}s"

    def check_image(path):
        proc = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            return False, proc.stderr.strip()[:160]
        width = height = 0
        for line in proc.stdout.splitlines():
            if "pixelWidth" in line:
                width = int(line.split(":")[1])
            if "pixelHeight" in line:
                height = int(line.split(":")[1])
        return width > 0 and height > 0, f"{width}x{height}"

    sample = []
    for group, fn in ((videos, check_video), (images, check_image)):
        take = min(args.sample, len(group))
        sample.extend((fn, f) for f in random.sample(group, take))
    for fn, name in sample:
        ok, info = fn(os.path.join(args.dest, name))
        if not ok:
            bad.append({"name": name, "error": info})
        log(("OK  " if ok else "BAD ") + f"{name} :: {info}")
    print(json.dumps({"files": len(files), "videos": len(videos), "images": len(images),
                      "checked": len(sample), "bad": bad}, ensure_ascii=False))
    return 1 if bad else 0
