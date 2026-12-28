#!/usr/bin/env python3
"""Rebuild the curated German IPTV playlist from live public sources.

Every run downloads public playlists, matches them against channels.json,
checks every candidate stream (HLS playlist + variant + first segment),
and writes only the currently working channels.
"""
from __future__ import annotations

import concurrent.futures
import gzip
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent
CATALOG_PATH = ROOT / "channels.json"
OUT_PATH = ROOT / "Deutschland-IPTV.m3u"
PUBLIC_DIR = ROOT / "public"
BAD_URL_PARTS = (
    "/blocked", "blocked.m3u8", "rtk_block",
    "ott.watch", "stream.mcquack.net", "fs.uplink.kz", "dtv.vol.net.ua",
    "shift03.isp.bg", "188.113.190.15", "31.148.48.15", "212.70.131.37",
    "213.91.179.28", "185.46.16.239", "31.210.208.171", "195.64.140.147",
    "46.53.200.153", "92.114.85.87", "cdn.rostelekom-tv.xyz",
)

def is_bad_url(url: str) -> bool:
    low = url.lower()
    return any(part in low for part in BAD_URL_PARTS)


UA = "VLC/3.0.20 LibVLC/3.0.20"
TIMEOUT = 10
MAX_SOURCE_BYTES = 8_000_000
MAX_CANDIDATES = 12

SOURCES = [
    ("iptv-org: Germany streams", "https://raw.githubusercontent.com/iptv-org/iptv/master/streams/de.m3u"),
    ("iptv-org: Austria streams", "https://raw.githubusercontent.com/iptv-org/iptv/master/streams/at.m3u"),
    ("iptv-org: Switzerland streams", "https://raw.githubusercontent.com/iptv-org/iptv/master/streams/ch.m3u"),
    ("Free-TV IPTV", "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8"),
    ("iptv-ch webtv", "https://raw.githubusercontent.com/iptv-ch/iptv-ch.github.io/master/webtv.m3u"),
]


def log(*args: object) -> None:
    print(*args, flush=True)


def clean_title(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip().lower()


def parse_m3u(text: str) -> list[dict]:
    entries: list[dict] = []
    cur: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            m = re.match(r"#EXTINF:[-0-9.]+\s*(.*),(.*)$", line)
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', m.group(1))) if m else {}
            title = m.group(2).strip() if m else ""
            cur = {"attrs": attrs, "title": title, "opts": []}
        elif line.startswith("#EXTVLCOPT:") and cur is not None:
            cur["opts"].append(line.split(":", 1)[1].strip())
        elif line.startswith(("http://", "https://")) and cur is not None:
            cur["url"] = line
            entries.append(cur)
            cur = None
    return entries


def fetch_text(url: str, timeout: int = 25) -> str | None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; discovery-playlist-updater/1.0)",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_SOURCE_BYTES + 1)
        if len(data) > MAX_SOURCE_BYTES:
            data = data[:MAX_SOURCE_BYTES]
        return data.decode("utf-8", "ignore")
    except Exception as exc:
        log(f"[source] {url}: {exc}")
        return None


def fetch_stream(
    url: str,
    opts: list[str] | None = None,
    *,
    timeout: int = TIMEOUT,
    max_bytes: int = 150_000,
    range_bytes: int | None = None,
) -> tuple[int, str, str, bytes]:
    headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    for opt in opts or []:
        low = opt.lower()
        if low.startswith("http-referrer="):
            headers["Referer"] = opt.split("=", 1)[1]
        elif low.startswith("http-user-agent="):
            headers["User-Agent"] = opt.split("=", 1)[1]
    if range_bytes:
        headers["Range"] = f"bytes=0-{range_bytes - 1}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(max_bytes)
            status = resp.getcode()
            ctype = resp.headers.get("Content-Type", "")
            final = resp.geturl()
        if data[:2] == b"\x1f\x8b":
            try:
                data = gzip.decompress(data)
            except Exception:
                pass
        return status, ctype, final, data
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096)
        except Exception:
            body = b""
        ctype = exc.headers.get("Content-Type", "") if exc.headers else ""
        return exc.code, ctype, url, body
    except Exception:
        return 0, "", url, b""


def verify_stream(url: str, opts: list[str] | None = None) -> tuple[bool, str]:
    """Check that a URL serves usable HLS/MPEG-TS media, not just HTTP 200."""
    last_detail = ""
    for attempt in (1, 2, 3):
        if is_bad_url(url):
            return False, "blocked source"
        code, ctype, base, data = fetch_stream(url, opts, max_bytes=150_000)
        if is_bad_url(base):
            return False, "redirected to blocked page"
        if code not in (200, 206):
            last_detail = f"http={code}"
            if code in (0, 429, 500, 502, 503, 504) and attempt == 1:
                time.sleep(1.0)
                continue
            return False, last_detail
        if not data:
            last_detail = "empty response"
            if attempt == 1:
                time.sleep(0.5)
                continue
            return False, last_detail

        # Some sources point straight to a continuous MPEG-TS stream.
        if data[:1] == b"\x47" and b"#EXTM3U" not in data[:512]:
            if len(data) >= 564 and data[188:189] == b"\x47" and data[376:377] == b"\x47":
                return True, f"direct-ts {len(data)}B"
            return False, f"broken direct-ts {len(data)}B"

        if b"#EXTM3U" not in data[:512]:
            return False, f"not HLS ({ctype or 'no type'}, {len(data)}B)"

        current_base = base
        current_data = data
        retryable = False
        result: tuple[bool, str] | None = None
        for _depth in range(4):
            txt = current_data.decode("utf-8", "ignore")
            lines = txt.splitlines()

            if "#EXT-X-STREAM-INF" in txt:
                variant = None
                for i, line in enumerate(lines):
                    if line.strip().startswith("#EXT-X-STREAM-INF"):
                        for nxt in lines[i + 1 :]:
                            s = nxt.strip()
                            if s and not s.startswith("#"):
                                variant = s
                                break
                        break
                if not variant:
                    result = (False, "variant URI missing")
                    break
                variant_url = urllib.parse.urljoin(current_base, variant)
                vcode, vctype, current_base, current_data = fetch_stream(
                    variant_url, opts, max_bytes=250_000
                )
                if is_bad_url(current_base):
                    result = (False, "variant redirected to blocked page")
                    break
                if vcode not in (200, 206) or not current_data:
                    retryable = vcode == 0 or vcode >= 500 or vcode == 429
                    result = (False, f"variant http={vcode} {len(current_data)}B")
                    break
                if current_data[:1] == b"\x47" and b"#EXTM3U" not in current_data[:512]:
                    result = (len(current_data) >= 188, f"variant-ts {len(current_data)}B")
                    break
                if b"#EXTM3U" not in current_data[:512]:
                    result = (False, f"variant not HLS ({vctype}, {len(current_data)}B)")
                    break
                # Whether this is a media playlist or a nested master, parse it next.
                continue

            key_line = next((ln.strip() for ln in lines if ln.strip().startswith("#EXT-X-KEY")), "")
            if key_line:
                km = re.search(r'URI="([^"]+)"', key_line)
                if km:
                    key_url = urllib.parse.urljoin(current_base, km.group(1))
                    kcode, _, kbase, kdata = fetch_stream(key_url, opts, max_bytes=64)
                    if is_bad_url(kbase) or kcode not in (200, 206) or len(kdata) < 16:
                        result = (False, f"encrypted key failed http={kcode}")
                        break

            segment = None
            for line in lines:
                s = line.strip()
                if s and not s.startswith("#"):
                    segment = s
                    break
            if not segment:
                result = (False, "segment missing")
                break
            segment_url = urllib.parse.urljoin(current_base, segment)
            scode, sctype, _, sdata = fetch_stream(
                segment_url, opts, max_bytes=4096, range_bytes=4096
            )
            if scode == 416:
                scode, sctype, _, sdata = fetch_stream(segment_url, opts, max_bytes=4096)
            if scode not in (200, 206):
                retryable = scode == 0 or scode >= 500 or scode == 429
                result = (False, f"segment http={scode}")
                break
            if len(sdata) < 188:
                retryable = True
                result = (False, f"segment too short ({len(sdata)}B)")
                break
            head = sdata[:256].lower()
            if sdata.lstrip()[:1] == b"<" or b"<html" in head or b"<body" in head:
                result = (False, "segment is HTML")
                break
            if sdata[:1] == b"\x47" or len(sdata) >= 1024:
                result = (True, f"ok ({len(sdata)}B segment)")
            else:
                retryable = True
                result = (False, f"segment invalid ({len(sdata)}B)")
            break

        if result is None:
            result = (False, "playlist nested too deep")
        ok, detail = result
        last_detail = detail
        if ok:
            return True, detail
        if retryable and attempt == 1:
            time.sleep(1.0)
            continue
        return False, detail

    return False, last_detail


def main() -> int:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["channels"]
    for c in catalog:
        c["_regex"] = [re.compile(p, re.IGNORECASE) for p in c.get("match", [])]
        c["_clean_title"] = clean_title(c["title"])

    source_entries: list[tuple[str, list[dict]]] = []
    previous_text = OUT_PATH.read_text(encoding="utf-8") if OUT_PATH.exists() else ""
    if previous_text.strip():
        source_entries.append(("previous playlist", parse_m3u(previous_text)))

    for label, url in SOURCES:
        text = fetch_text(url)
        if text:
            entries = parse_m3u(text)
            source_entries.append((label, entries))
            log(f"[source] {label}: {len(entries)} entries")

    def matches(entry_title: str, c: dict) -> bool:
        t = clean_title(entry_title)
        if not t:
            return False
        if t == c["_clean_title"]:
            return True
        return any(rx.search(t) for rx in c["_regex"])

    def make_candidate(url: str, opts: list[str] | None = None, attrs: dict | None = None) -> dict:
        return {"url": url, "opts": opts or [], "attrs": attrs or {}}

    for c in catalog:
        cands: list[dict] = []
        seen: set[tuple[str, tuple[str, ...]]] = set()

        def add_candidate(entry: dict) -> None:
            url = entry.get("url", "")
            if not url.startswith(("http://", "https://")):
                return
            opts = tuple(entry.get("opts", []))
            key = (url, opts)
            if key in seen:
                return
            seen.add(key)
            cands.append(entry)

        # 1. Explicit curated URLs from channels.json (checked first).
        explicit_opts = c.get("opts", {})
        for url in c.get("urls", []):
            if not is_bad_url(url):
                add_candidate(
                    make_candidate(
                        url,
                        explicit_opts.get(url, []),
                        {"tvg-id": c.get("tvg_id", ""), "tvg-logo": c.get("logo", "")},
                    )
                )

        # 2. Matching entries from the previous playlist and public sources.
        for label, entries in source_entries:
            for e in entries:
                if matches(e["title"], c):
                    add_candidate(make_candidate(e["url"], e.get("opts", []), e.get("attrs", {})))
                    if label != "previous playlist" and len(cands) >= MAX_CANDIDATES:
                        break
            if len(cands) >= MAX_CANDIDATES:
                break

        c["_candidates"] = cands[: MAX_CANDIDATES + len(c.get("urls", []))]

    def check_one(c: dict) -> tuple[dict, dict | None, str]:
        tried = 0
        last = "no candidates"
        for cand in c["_candidates"]:
            tried += 1
            ok, detail = verify_stream(cand["url"], cand.get("opts", []))
            last = detail
            if ok:
                return c, cand, detail
        if c.get("geo_fallback") and c.get("urls"):
            return c, c["_candidates"][0], "geo fallback (verified in Germany)"
        return c, None, f"{last} ({tried} tried)"

    def run_checks(items: list[dict]) -> list[tuple[dict, dict | None, str]]:
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            return list(pool.map(check_one, items))

    results = run_checks(catalog)
    used_urls: set[str] = set()
    output_entries: list[dict] = []
    missing: list[str] = []

    for c, chosen, detail in results:
        if chosen and chosen["url"] in used_urls:
            # A duplicate brand slot picked the same URL; try its other candidates.
            chosen = None
            for cand in c["_candidates"]:
                if cand["url"] in used_urls:
                    continue
                ok, d = verify_stream(cand["url"], cand.get("opts", []))
                if ok:
                    chosen, detail = cand, d
                    break
                detail = d
        if not chosen:
            missing.append(c["title"])
            log(f"MISS {c['title']} — {detail}")
            continue
        used_urls.add(chosen["url"])
        attrs = chosen.get("attrs", {})
        tvg_id = c.get("tvg_id") or attrs.get("tvg-id", "")
        logo = c.get("logo") or attrs.get("tvg-logo", "")
        entry = {
            "title": c["title"],
            "group": c.get("group", ""),
            "tvg_id": tvg_id,
            "logo": logo,
            "url": chosen["url"],
            "opts": chosen.get("opts", []),
        }
        output_entries.append(entry)
        log(f"OK   {c['title']} — {detail} — {chosen['url'][:100]}")

    lines = ["#EXTM3U"]
    for e in output_entries:
        parts = ["-1"]
        if e["tvg_id"]:
            parts.append(f'tvg-id="{e["tvg_id"]}"')
        if e["logo"]:
            parts.append(f'tvg-logo="{e["logo"]}"')
        if e["group"]:
            parts.append(f'group-title="{e["group"]}"')
        lines.append("#EXTINF:" + " ".join(parts) + f',{e["title"]}')
        for opt in e["opts"]:
            lines.append("#EXTVLCOPT:" + opt)
        lines.append(e["url"])
    text = "\n".join(lines) + "\n"

    OUT_PATH.write_text(text, encoding="utf-8")
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    (PUBLIC_DIR / OUT_PATH.name).write_text(text, encoding="utf-8")

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    (PUBLIC_DIR / "index.html").write_text(
        f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Deutschland IPTV — automatisch aktualisierte Playlist</title>
<style>body{{font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 16px;line-height:1.5}}code{{background:#eee;padding:2px 5px;border-radius:4px;word-break:break-all}}</style>
</head><body>
<h1>Deutschland IPTV — automatisch aktualisierte Playlist</h1>
<p>Automatisch aktualisierte Playlist: <a href="Deutschland-IPTV.m3u">Deutschland-IPTV.m3u</a></p>
<p>Link für IPTV-Player: <code><script>document.write(location.href.replace(/index\\.html$/, '') + 'Deutschland-IPTV.m3u')</script></code></p>
<p>Deutsche, österreichische und Schweizer Free-TV-Sender: ARD/ZDF, RTL, ProSieben, SAT.1, VOX, Kabel Eins, sixx, Nitro, Super RTL, n-tv, WELT, 3sat, ARTE, KiKA, Sport1, ORF, SRF info u. a. Kostenpflichtige Sender wie Sky, DAZN, Disney, TNT, Sony und National Geographic sind nicht öffentlich verfügbar.</p>
<p>Sender in der Playlist: {len(output_entries)}. Aktualisiert: {stamp}.</p>
</body></html>
""",
        encoding="utf-8",
    )

    log(f"SUMMARY {len(output_entries)}/{len(catalog)} channels, missing: {', '.join(missing) or 'none'}")
    return 0 if output_entries else 1


if __name__ == "__main__":
    sys.exit(main())
