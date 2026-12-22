# dsh-x-media-download

Download **every media item of an X (Twitter) account** to local disk: page the whole `/all`
timeline by Bottom cursor (retweets collapse onto the original post), add the account's own
`/media` timeline, download the gap serially, write the userscript record table back, and
verify with ffprobe / sips.

This plugin is a real run turned into a product: the runbook and the scars live in
[`skill/SKILL.md`](skill/SKILL.md), the mechanical work in `scripts/xma.py`, and the model
drives it through five tools.

> Reads your own session only; cookies never leave the machine. No clicking, no scrolling.

Media means photos, videos and GIFs attached to a post, **plus the preview image of a post
that only carries a link card** (`kind=card`). The page userscript ignores those, so their
button stays blue forever; the plugin archives them and writes the record itself.

## Install

```bash
dsh plugin --profile desktop add github:gpboyer2/dsh-x-media-download
```

Restart Harness. The repo ships `cordis.patch.yml` and the `dsh.bundle` declaration.

Requirements: `python3` with `yt-dlp` (to decrypt the Chrome session), `ffprobe` / `sips`
for verification, macOS + Chrome for `x_media_inject` only.

## Tools

| Tool | Does | Writes |
|---|---|---|
| `x_media_plan` | Enumerate `/all` + own `/media`, report tweets / media / present / gap / size estimate / free space | state dir |
| `x_media_download` | Serial gap download: `.part` then rename, 2.5–6 s apart, rest every 40, 429 backoff, low-disk pause | target dir |
| `x_media_records` | Rebuild the `xmd_records_v1` table from `@author_tweetId_index.ext` | one JSON |
| `x_media_verify` | ffprobe / sips spot-check, returns bad files | nothing |
| `x_media_inject` | Write the table into the open X tab in chunks (AppleScript) | page localStorage |

The same script runs standalone:

```bash
python3 scripts/xma.py plan someone --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py download --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py records  --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py verify   --dest /Volumes/Twitter/twitter-2026121301
```

## What the skill encodes

Five fixed phases (enumerate → report → download → write records → verify) plus the pitfalls:

- retweets resolve to the original author/tweet id; the outer button on a retweet never works;
- pinned posts are not in `UserTweets`; the own-media tab must be fetched separately;
- dedupe by **tweet id + index**, never by whole filename (authors rename);
- a CDN 403 is not an expired session — only `x.com` 401/403 stops the run;
- `.part` then rename, because external drives drop out mid-write;
- photos use `name=orig` and keep their real extension;
- a post whose only picture is a link-card preview gets `kind=card` archived too, but only
  when it has no real media, so one post never yields two files for the same picture;
- 429 waits for `x-rate-limit-reset` plus 20–60 s jitter;
- state and tools live in `~/.dsh/plugin-state/...`, never `/tmp`.

## Config

```yaml
- insert:
    - id: x-media-download
      name: dsh-x-media-download
      config:
        python: ""
        stateDir: ~/.dsh/plugin-state/x-media-download
        timeoutMs: 3600000
```

## Limits

- `inject` is macOS-only and needs a logged-in X tab.
- GraphQL query ids rotate with X deploys; the table holds the tested values and the error
  message tells you how to refresh them.
- `/all` has a history cap; `plan` reports the gap instead of pretending it is complete.
- Media only — no post text, no replies.

## License

MITNC-1.0 (MIT + NO CLAUDE) — see [LICENSE](LICENSE).
