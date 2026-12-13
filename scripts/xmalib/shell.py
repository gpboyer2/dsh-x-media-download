"""AppleScript / Chrome 页面注入的公共层：找标签页、执行 JS。

@module xmalib.shell
"""

from __future__ import annotations

import subprocess

from .errors import XmaError

FIND_TAB = """tell application id "com.google.Chrome"
set found to ""
repeat with i from 1 to count of windows
  repeat with j from 1 to count of tabs of window i
    if (URL of tab j of window i) contains "{needle}" then
      set found to (i as string) & "," & (j as string)
      exit repeat
    end if
  end repeat
  if found is not "" then exit repeat
end repeat
return found
end tell"""


def osascript(script: str) -> str:
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if proc.returncode != 0:
        raise XmaError("osascript failed: " + (proc.stderr or proc.stdout).strip()[:400])
    return (proc.stdout or "").strip()


def find_tab(needle: str) -> str:
    """返回 "window,tab"；没有匹配的标签页就返回空串。"""
    return osascript(FIND_TAB.replace("{needle}", needle))


def run_js(window: str, tab: str, script: str) -> str:
    escaped = script.replace("\\", "\\\\").replace('"', '\\"')
    return osascript(f'tell application id "com.google.Chrome" to tell window {window} '
                     f'to execute tab {tab} javascript "{escaped}"')
