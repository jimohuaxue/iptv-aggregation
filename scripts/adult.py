#!/usr/bin/env python3
"""Adult / NSFW channels: separate playlist, separate health check, never mixed into the main list."""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import healthcheck  # noqa: E402
from common import DATA, OUTPUT, clean_name, load_config, norm_key, setup_logging, slugify  # noqa: E402
from parse_m3u import parse_m3u  # noqa: E402

GROUP_SHOW = "🔞 情色综艺·秀场"
GROUP_CN = "🔞 中文专区"
GROUP_MOVIE = "🔞 成人电影"

SHOW_KEYS = ("miami", "jenny", "babestation", "live cams", "visit-x", "o-la-la", "olala", "mycam")
CN_KEYS = ("东热", "一本", "二本", "三本", "松视", "玩美", "限制级", "欧美", "麻豆", "swag", "91")
BAD_ID = {"japan", "usa", "china", "korea", "adult", "xxx"}
# 上游把一些 AdultIPTV 镜像频道挂上了中文占位名（松视/玩美台/限制级/欧美/一本…），会重复且名不副实
MIRROR_HOSTS = ("redtraffic", "adultiptv.net", "mycamtv.com", "fasterwebtv.com")


def classify(name: str) -> str:
    n = name.lower()
    if any(k in n for k in SHOW_KEYS):
        return GROUP_SHOW
    if any(k in name for k in CN_KEYS) or any(k in n for k in ("dongre", "tokyohot")):
        return GROUP_CN
    return GROUP_MOVIE


def is_excluded(name: str, cfg) -> bool:
    n = name.lower()
    for kw in cfg.get("adult", {}).get("exclude_keywords", []):
        if kw.lower() in n:
            return True
    return False


def make_id(raw_id: str, name: str, country: str) -> str:
    base = (raw_id or "").split("@")[0].strip()
    if base and "." in base and base.lower() not in BAD_ID:
        return base
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", name.lower())
    return f"{slug or 'adult'}.adult"


def parse_adult(cfg, log) -> list[dict]:
    files = sorted((DATA / "adult").glob("*.m3u"))
    if not files:
        log.warning("no adult M3U files in data/adult")
        return []
    out, seen_urls, seen_keys = [], set(), set()
    skipped = defaultdict(int)
    for path in files:
        for e in parse_m3u(path):
            url = (e.get("url") or "").strip()
            if not url.lower().startswith(("http://", "https://")):
                skipped["non_http"] += 1
                continue
            name = clean_name(e["name"])
            name = re.sub(r"\s*\|\s*[A-Za-z]{2}\s*$", "", name).strip()
            if not name:
                skipped["no_name"] += 1
                continue
            if is_excluded(name, cfg):
                skipped["excluded"] += 1
                continue
            if any(k in name for k in CN_KEYS) and any(h in url for h in MIRROR_HOSTS):
                skipped["mislabeled_mirror"] += 1
                continue
            attrs = e["attrs"]
            cid = make_id(attrs.get("tvg-id", ""), name, attrs.get("tvg-country", ""))
            key = (cid, url)
            if url in seen_urls or key in seen_keys:
                skipped["duplicate"] += 1
                continue
            seen_urls.add(url)
            seen_keys.add(key)
            out.append({
                "id": cid,
                "name": name,
                "group": classify(name),
                "logo": attrs.get("tvg-logo") or "",
                "url": url,
                "user_agent": e.get("user_agent") or "",
                "referrer": e.get("referrer") or "",
                "source": path.stem,
            })
    out.sort(key=lambda c: (c["group"], c["name"].lower(), c["url"]))
    log.info("adult: %d entries, %d unique names, skipped=%s",
             len(out), len({norm_key(c["name"]) for c in out}), dict(skipped))
    return out


def write_m3u(path: Path, channels: list[dict], max_per: int | None = None):
    groups = defaultdict(list)
    for c in channels:
        groups[c["group"]].append(c)
    tmp = path.with_suffix(".m3u.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")
        for g in sorted(groups):
            for c in sorted(groups[g], key=lambda x: (x["name"].lower(), x["url"])):
                attrs = [f'tvg-id="{c["id"]}"', f'tvg-logo="{c.get("logo", "")}"', f'group-title="{g}"']
                f.write(f'#EXTINF:-1 {" ".join(attrs)},{c["name"]}\n')
                if c.get("user_agent"):
                    f.write(f'#EXTVLCOPT:http-user-agent={c["user_agent"]}\n')
                f.write(c["url"] + "\n")
    tmp.replace(path)


def build_adult(cfg, log, skip_health: bool = False, health: dict | None = None) -> dict:
    if not cfg.get("adult", {}).get("enabled", False):
        return {}
    channels = parse_adult(cfg, log)
    (DATA / "adult_channels.json").write_text(json.dumps(channels, ensure_ascii=False, indent=1), encoding="utf-8")
    if not channels:
        return {"entries": 0, "working": 0}
    if health is None:
        hp = DATA / "adult_health.json"
        if skip_health and hp.exists():
            health = json.loads(hp.read_text(encoding="utf-8"))
        else:
            health = asyncio.run(healthcheck.run_checks(channels, cfg, log))
            hp.write_text(json.dumps(health, ensure_ascii=False), encoding="utf-8")

    write_m3u(OUTPUT / "iptv_adult.m3u", channels)
    ok_urls = {u for u, r in health.items() if r.get("ok")}
    by_key = defaultdict(list)
    for c in channels:
        if c["url"] in ok_urls:
            by_key[norm_key(c["name"])].append(c)
    working = []
    for lst in by_key.values():
        lst.sort(key=lambda c: health[c["url"]].get("ms", 99999))
        working.extend(lst[:2])
    write_m3u(OUTPUT / "iptv_adult_working.m3u", working)

    by_group = defaultdict(lambda: {"entries": 0, "working": 0})
    for c in channels:
        by_group[c["group"]]["entries"] += 1
        if c["url"] in ok_urls:
            by_group[c["group"]]["working"] += 1
    stats = {
        "entries": len(channels),
        "unique_channels": len({norm_key(c["name"]) for c in channels}),
        "checked_urls": len(health),
        "ok_urls": len(ok_urls),
        "working_channels": len({norm_key(c["name"]) for c in working}),
        "working_entries": len(working),
        "groups": dict(by_group),
    }
    log.info("adult build: entries=%d ok=%d/%d working_channels=%d",
             stats["entries"], stats["ok_urls"], stats["checked_urls"], stats["working_channels"])
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skip-health", action="store_true")
    args = ap.parse_args(argv)
    cfg = load_config()
    log = setup_logging("adult", cfg)
    stats = build_adult(cfg, log, skip_health=args.skip_health)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
