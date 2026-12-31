#!/usr/bin/env python3
"""One-shot pipeline: fetch -> parse -> EPG -> health check -> probe -> playlists -> stats."""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import epg as epg_mod  # noqa: E402
import fetch_sources  # noqa: E402
import healthcheck  # noqa: E402
import parse_m3u  # noqa: E402
import quality
import probe as probe_mod  # noqa: E402
from common import DATA, OUTPUT, fmt_size, load_config, setup_logging  # noqa: E402

CN_GROUPS_ORDER = ["央视频道", "卫视频道", "港澳台", "地方频道"]
CN_COUNTRIES = ("CN", "HK", "MO", "TW")


def esc_attr(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def group_label(c: dict, cfg: dict) -> str:
    country = c.get("country") or "International"
    if country == "International":
        return "🌍 International"
    if cfg.get("playlist", {}).get("flags", True) and c.get("flag"):
        return f"{c['flag']} {country}"
    return country


def write_m3u(path: Path, channels: list[dict], cfg: dict, epg_url: str):
    keep_ua = cfg.get("playlist", {}).get("keep_user_agent", True)
    groups = defaultdict(list)
    for c in channels:
        groups[group_label(c, cfg)].append(c)

    def gsort(k):
        return (k.startswith("🌍"), k.lower())

    tmp = path.with_suffix(".m3u.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"\n')
        for g in sorted(groups, key=gsort):
            for c in sorted(groups[g], key=lambda x: (x["name"].lower(), x.get("quality", ""), x["url"])):
                display = c["name"]
                if c.get("quality") and f"({c['quality']})" not in display:
                    display = f"{display} ({c['quality']})"
                attrs = [f'tvg-id="{esc_attr(c["id"])}"',
                         f'tvg-logo="{esc_attr(c.get("logo", ""))}"',
                         f'group-title="{esc_attr(g)}"']
                if keep_ua and c.get("user_agent"):
                    attrs.append(f'http-user-agent="{esc_attr(c["user_agent"])}"')
                if keep_ua and c.get("referrer"):
                    attrs.append(f'http-referrer="{esc_attr(c["referrer"])}"')
                f.write(f'#EXTINF:-1 {" ".join(attrs)},{display}\n')
                if keep_ua and c.get("user_agent"):
                    f.write(f'#EXTVLCOPT:http-user-agent={c["user_agent"]}\n')
                if keep_ua and c.get("referrer"):
                    f.write(f'#EXTVLCOPT:http-referrer={c["referrer"]}\n')
                f.write(c["url"] + "\n")
    tmp.replace(path)


def cn_group(c: dict) -> str:
    name = c["name"]
    up = name.upper()
    cid = c["id"].upper()
    cc = c.get("country_code", "")
    if cc in ("HK", "MO", "TW"):
        return "港澳台"
    if "CCTV" in cid or "CCTV" in up or "CGTN" in up or "央视" in name:
        return "央视频道"
    if "卫视" in name or "卫视" in c.get("raw_name", "") or "Satellite" in name:
        return "卫视频道"
    if any(k in name for k in ("凤凰", "TVB", "翡翠", "明珠", "HOY", "ViuTV", "中天", "三立",
                                "东森", "民视", "台视", "华视", "公视", "无线", "RTHK", "港台", "澳视", "莲花")):
        return "港澳台"
    return "地方频道"


def res_info(c: dict, probe: dict) -> tuple[str, int]:
    return probe_mod.measured_size((probe or {}).get(c["url"]))


def tv_urls(health, probe):
    return {u for u, h in health.items() if h.get("ok") and probe.get(u, {}).get("err") != "audio_only"}


def cn_entries(channels, ok_urls, probe, health, min_rank=0):
    out = []
    for c in channels:
        if c.get("country_code") not in CN_COUNTRIES or c["url"] not in ok_urls:
            continue
        p = (probe or {}).get(c["url"]) or {}
        if p.get("err") == "audio_only":
            continue  # 纯音频/电台，不算电视台
        res, rank = res_info(c, probe)
        if rank < min_rank:
            continue
        out.append({**c, "group": cn_group(c), "res": res, "rank": rank,
                    "ms": health.get(c["url"], {}).get("ms", 99999)})
    return out


def write_cn_m3u(path: Path, entries: list[dict], cfg: dict, epg_url: str):
    keep_ua = cfg.get("playlist", {}).get("keep_user_agent", True)
    groups = defaultdict(list)
    for e in entries:
        groups[e["group"]].append(e)
    order = CN_GROUPS_ORDER + sorted(set(groups) - set(CN_GROUPS_ORDER))
    tmp = path.with_suffix(".m3u.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"\n')
        for g in order:
            for e in sorted(groups.get(g, []), key=lambda x: (x["id"].lower(), x.get("order", 0), -x["rank"], x["ms"], x["name"].lower(), x["url"])):
                display = e["name"]
                m = re.match(r"^CCTV[- ]?0?(\d+)(.*)$", display, re.I)
                if m:
                    display = f"CCTV-{m.group(1)}{m.group(2)}"
                if e["res"] and f"[{e['res']}]" not in display:
                    display = f"{display} [{e['res']}]"
                attrs = [f'tvg-id="{esc_attr(e["id"])}"',
                         f'tvg-logo="{esc_attr(e.get("logo", ""))}"',
                         f'group-title="{esc_attr(g)}"']
                if keep_ua and e.get("user_agent"):
                    attrs.append(f'http-user-agent="{esc_attr(e["user_agent"])}"')
                if keep_ua and e.get("referrer"):
                    attrs.append(f'http-referrer="{esc_attr(e["referrer"])}"')
                f.write(f'#EXTINF:-1 {" ".join(attrs)},{display}\n')
                if keep_ua and e.get("user_agent"):
                    f.write(f'#EXTVLCOPT:http-user-agent={e["user_agent"]}\n')
                if keep_ua and e.get("referrer"):
                    f.write(f'#EXTVLCOPT:http-referrer={e["referrer"]}\n')
                f.write(e["url"] + "\n")
    tmp.replace(path)


def build_cn(channels, ok_urls, health, probe, cfg, epg_url, log) -> dict:
    all_entries = cn_entries(channels, ok_urls, probe, health, 0)
    hd_entries = [e for e in all_entries if e["rank"] >= 720]
    fhd_entries = [e for e in all_entries if e["rank"] >= 1080]
    uhd_entries = [e for e in all_entries if e["rank"] >= 2160]
    write_cn_m3u(OUTPUT / "iptv_cn.m3u", all_entries, cfg, epg_url)
    write_cn_m3u(OUTPUT / "iptv_cn_hd.m3u", hd_entries, cfg, epg_url)
    write_cn_m3u(OUTPUT / "iptv_cn_1080p.m3u", fhd_entries, cfg, epg_url)
    write_cn_m3u(OUTPUT / "iptv_cn_4k.m3u", uhd_entries, cfg, epg_url)

    cn_ch = [c for c in channels if c.get("country_code") in CN_COUNTRIES]
    groups = defaultdict(lambda: {"entries": 0, "working_entries": 0, "channels": set(), "working_channels": set()})
    for c in cn_ch:
        g = cn_group(c)
        groups[g]["entries"] += 1
        groups[g]["channels"].add(c["id"])
        if c["url"] in ok_urls:
            groups[g]["working_entries"] += 1
            groups[g]["working_channels"].add(c["id"])
    res_counter = Counter((e["res"] or "未知") for e in all_entries)
    stats = {
        "channels": len({c["id"] for c in cn_ch}),
        "working_channels": len({e["id"] for e in all_entries}),
        "entries": len(cn_ch),
        "working_entries": len(all_entries),
        "hd_working_entries": len(hd_entries),
        "fhd_working_entries": len(fhd_entries),
        "uhd_working_entries": len(uhd_entries),
        "hd_channels": len({e["id"] for e in hd_entries}),
        "fhd_channels": len({e["id"] for e in fhd_entries}),
        "uhd_channels": len({e["id"] for e in uhd_entries}),
        "resolutions": dict(res_counter.most_common()),
        "groups": {g: {"entries": v["entries"], "working_entries": v["working_entries"],
                       "channels": len(v["channels"]), "working_channels": len(v["working_channels"])}
                   for g, v in groups.items()},
    }
    log.info("CN: channels=%d working=%d entries=%d working_entries=%d 720p+=%d 1080p+=%d 4K=%d res=%s",
             stats["channels"], stats["working_channels"], stats["entries"], stats["working_entries"],
             stats["hd_working_entries"], stats["fhd_working_entries"], stats["uhd_working_entries"],
             stats["resolutions"])
    return stats


def build_quality(channels, health, probe, cfg, epg_url, skip=False):
    # A cached parse-only rebuild must not turn old measurements into today's hits.
    now = int(time.time())
    available = quality.recent(health, now, cfg.get('quality', {}).get('health_age_hours', 24))
    urls = tv_urls(available, probe)
    rows = cn_entries(channels, urls, probe, available)
    rows.extend(c for c in channels if c["url"] in urls and c.get("country_code") not in CN_COUNTRIES)
    plans, summary = quality.evaluate(DATA, rows, available, probe, cfg.get('quality', {}), skip)
    for name, items in plans.items():
        writer = write_cn_m3u if name.startswith("iptv_cn_") else write_m3u
        writer(OUTPUT / (name + '.m3u'), items, cfg, epg_url)
    return summary


def build_country_playlists(channels, ok_urls, cfg, epg_url, log):
    d = OUTPUT / "countries"
    d.mkdir(exist_ok=True)
    by_cc = defaultdict(list)
    name_by_cc = {}
    for c in channels:
        if c["url"] not in ok_urls:
            continue
        cc = c.get("country_code") or "INT"
        by_cc[cc].append(c)
        name_by_cc[cc] = c.get("country") or "International"
    index = []
    for cc, lst in sorted(by_cc.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        write_m3u(d / f"{cc}.m3u", lst, cfg, epg_url)
        index.append({"code": cc, "country": name_by_cc[cc], "entries": len(lst),
                      "channels": len({x["id"] for x in lst})})
    for path in d.glob("*.m3u"):
        if re.fullmatch(r"[A-Z]{2}|INT", path.stem) and path.stem not in by_cc:
            path.unlink()
    (d / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("country playlists: %d files (top: %s)", len(index),
             ", ".join(f"{i['code']}={i['channels']}" for i in index[:6]))
    return index


def build_stats(channels, matched, health, epg_info, cfg, tv=None):
    epg_ids = set((epg_info or {}).get("written_ids") or matched or {})
    ok_urls = {u for u, r in (health or {}).items() if r.get("ok")}
    watchable = ok_urls if tv is None else tv
    countries = defaultdict(lambda: {"entries": 0, "channels": set(), "epg": set(), "working": set()})
    for c in channels:
        d = countries[c["country"]]
        d["entries"] += 1
        d["channels"].add(c["id"])
        if c["id"] in epg_ids:
            d["epg"].add(c["id"])
        if c["url"] in watchable:
            d["working"].add(c["id"])

    rows = []
    for name, d in countries.items():
        rows.append({
            "country": name,
            "entries": d["entries"],
            "channels": len(d["channels"]),
            "epg_channels": len(d["epg"]),
            "working_channels": len(d["working"]),
        })
    rows.sort(key=lambda r: (-r["channels"], r["country"]))

    total_ch = len({c["id"] for c in channels})
    total_ok_ch = len({c["id"] for c in channels if c["url"] in watchable})
    stats = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "entries": len(channels),
        "unique_channels": total_ch,
        "countries": len(rows),
        "epg": {
            "matched_channels": len(epg_ids & {c["id"] for c in channels}),
            "coverage_pct": round(100.0 * len(epg_ids & {c["id"] for c in channels}) / max(total_ch, 1), 1),
            "programmes": (epg_info or {}).get("programmes", 0),
            "size": (epg_info or {}).get("bytes", 0),
            "gz_size": (epg_info or {}).get("gz_bytes", 0),
        },
        "health": {
            "checked_urls": len(health or {}),
            "ok_urls": len(ok_urls),
            "ok_pct": round(100.0 * len(ok_urls) / max(len(health or {}), 1), 1),
            "working_channels": total_ok_ch,
        },
        "countries_top": rows[:30],
        "countries_no_epg": [r["country"] for r in rows if r["epg_channels"] == 0][:40],
    }
    return stats


def write_report(path: Path, stats, cfg):
    s = stats
    base = cfg["serve"]["public_url"].rstrip("/")
    lines = []
    lines.append("# IPTV 聚合报告\n")
    lines.append(f"- 生成时间：{s['generated_at']}")
    lines.append(f"- 频道条目：{s['entries']}（去重后 {s['unique_channels']} 个频道，{s['countries']} 个国家/地区）")
    lines.append(f"- 节目单：{s['epg']['matched_channels']} 个频道有 EPG（覆盖率 {s['epg']['coverage_pct']}%），"
                 f"{s['epg']['programmes']} 条节目，epg.xml {fmt_size(s['epg']['size'])}（gz {fmt_size(s['epg']['gz_size'])}）")
    lines.append(f"- 测速：{s['health']['ok_urls']}/{s['health']['checked_urls']} 个源可访问（{s['health']['ok_pct']}%），"
                 f"{s['health']['working_channels']} 个频道至少有 1 个可用源")
    cn = s.get("cn") or {}
    if cn:
        res_txt = "、".join(f"{k} {v} 条" for k, v in (cn.get("resolutions") or {}).items())
        lines.append(f"- 中文频道（含港澳台）：{cn['channels']} 个频道 / {cn['entries']} 条；可用 {cn['working_channels']} 个频道 / "
                     f"{cn['working_entries']} 条；720p+ {cn['hd_working_entries']} 条，1080p+ {cn['fhd_working_entries']} 条，"
                     f"4K/8K {cn['uhd_working_entries']} 条")
        lines.append(f"  - 分辨率分布（可用源）：{res_txt or '无'}")
        gtxt = "；".join(f"{g} {v['working_channels']}/{v['channels']} 个频道可用" for g, v in (cn.get("groups") or {}).items())
        lines.append(f"  - 分组：{gtxt}")
    q = s.get("quality") or {}
    if q:
        lines.append(f"- 视频抽检：{q['decoded']}/{q['sampled']} 条解码通过；最近七天最多有 {q['max_days']} 天观测。")
        lines.append("- 精选订阅：" + "、".join(f"`{name}.m3u` {count} 条" for name, count in q['entries'].items()))
    ad = s.get("adult") or {}
    if ad and ad.get("entries"):
        lines.append(f"- 成人频道（单独列表）：{ad['entries']} 条 / {ad.get('unique_channels', 0)} 个频道，"
                     f"{ad.get('ok_urls', 0)}/{ad.get('checked_urls', 0)} 个源可访问，"
                     f"{ad.get('working_channels', 0)} 个频道可用")
    lines.append("")
    lines.append("## 频道最多的国家/地区\n")
    lines.append("| 国家/地区 | 条目 | 频道 | 有EPG | 可用频道 |")
    lines.append("|---|---:|---:|---:|---:|")
    for r in s["countries_top"][:20]:
        lines.append(f"| {r['country']} | {r['entries']} | {r['channels']} | {r['epg_channels']} | {r['working_channels']} |")
    lines.append("")
    lines.append("## 使用方式\n")
    lines.append(f"- 中文优选：`{base}/iptv_cn_best.m3u`，解码实测：`{base}/iptv_cn_verified.m3u`")
    lines.append(f"- 全量播放列表：`{base}/iptv.m3u`")
    lines.append(f"- 可用源精简列表：`{base}/iptv_working.m3u`")
    lines.append(f"- 中文频道（多分辨率，含港澳台）：`{base}/iptv_cn.m3u`")
    lines.append(f"- 中文 720p+：`{base}/iptv_cn_hd.m3u`")
    lines.append(f"- 中文 1080p+：`{base}/iptv_cn_1080p.m3u`")
    lines.append(f"- 中文 4K/8K：`{base}/iptv_cn_4k.m3u`")
    lines.append(f"- 按国家/地区拆分：`{base}/countries/<CC>.m3u`（索引 `{base}/countries/index.json`）")
    lines.append(f"- 节目单：`{base}/epg.xml`")
    if ad and ad.get("entries"):
        lines.append(f"- 成人/情色列表（单独）：`{base}/iptv_adult.m3u`（全量）、`{base}/iptv_adult_working.m3u`（仅可用源）")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skip-fetch", action="store_true")
    ap.add_argument("--skip-health", action="store_true")
    ap.add_argument("--skip-epg", action="store_true")
    ap.add_argument("--skip-probe", action="store_true")
    ap.add_argument("--skip-decode", action="store_true", help="reuse recent decoder checks only")
    ap.add_argument("--force-fetch", action="store_true")
    ap.add_argument("--limit-health", type=int, default=0, help="only check first N URLs (debug)")
    args = ap.parse_args(argv)

    cfg = load_config()
    log = setup_logging("build", cfg)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    if not args.skip_fetch:
        argv_fetch = ["--force"] if args.force_fetch else []
        try:
            fetch_sources.main(argv_fetch)
        except Exception as e:  # noqa: BLE001
            log.warning("fetch failed, continuing with cached data: %s", e)
        log.info("fetch finished (%.0fs)", time.time() - t0)

    parse_m3u.main([])
    channels = json.loads((DATA / "channels.json").read_text(encoding="utf-8"))

    matched = {}
    epg_info = {"programmes": 0, "bytes": 0, "gz_bytes": 0}
    if not args.skip_epg and cfg["epg"].get("enabled", True):
        epg_info = epg_mod.build_epg(cfg, channels, log)
        matched = epg_info.get("matched", {})
    else:
        mp = DATA / "epg_match.json"
        if mp.exists():
            matched = json.loads(mp.read_text(encoding="utf-8"))
        if (OUTPUT / "epg.xml").exists():
            epg_info["bytes"] = (OUTPUT / "epg.xml").stat().st_size
        if (OUTPUT / "epg.xml.gz").exists():
            epg_info["gz_bytes"] = (OUTPUT / "epg.xml.gz").stat().st_size
        if (DATA / "epg_stats.json").exists():
            old = json.loads((DATA / "epg_stats.json").read_text(encoding="utf-8"))
            epg_info.update(old)
    (DATA / "epg_stats.json").write_text(json.dumps(
        {k: v for k, v in epg_info.items() if k != "matched"}, ensure_ascii=False), encoding="utf-8")
    (DATA / "epg_match.json").write_text(json.dumps(matched or {}, ensure_ascii=False), encoding="utf-8")

    health = {}
    if not args.skip_health and cfg["health"].get("enabled", True):
        to_check = channels
        if args.limit_health:
            to_check = channels[: args.limit_health]
        existing = {}
        hp = DATA / "health.json"
        if hp.exists():
            try:
                existing = json.loads(hp.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                existing = {}
        health = asyncio.run(healthcheck.run_checks(to_check, cfg, log, existing=existing))
        (DATA / "health.json").write_text(json.dumps(health, ensure_ascii=False), encoding="utf-8")
    else:
        hp = DATA / "health.json"
        if hp.exists():
            health = json.loads(hp.read_text(encoding="utf-8"))

    # 只保留当前列表里的 URL，避免历史缓存把统计分母撑大
    url_set = {c["url"] for c in channels}
    health = {u: r for u, r in health.items() if u in url_set}
    (DATA / "health.json").write_text(json.dumps(health, ensure_ascii=False), encoding="utf-8")

    probe = probe_mod.probe_cn(cfg, channels, health, log, skip=args.skip_probe)

    probe = quality.recent(probe, int(time.time()), cfg.get('probe', {}).get('max_age_hours', 24))
    base = cfg["serve"]["public_url"].rstrip("/")
    epg_url = f"{base}/epg.xml"
    ok_urls = tv_urls(health, probe)

    # full playlist
    write_m3u(OUTPUT / "iptv.m3u", channels, cfg, epg_url)

    # working playlist: only healthy streams; CN keeps every working source (multi-resolution)
    max_per = int(cfg.get("playlist", {}).get("max_streams_per_channel", 3))
    cn_keep_all = cfg.get("playlist", {}).get("cn_keep_all", True)
    by_id = defaultdict(list)
    for c in channels:
        if c["url"] in ok_urls:
            by_id[c["id"]].append(c)
    working = []
    for cid, lst in by_id.items():
        if cn_keep_all and lst[0].get("country_code") in CN_COUNTRIES:
            lst.sort(key=lambda c: (-res_info(c, probe)[1], health[c["url"]].get("ms", 99999)))
            working.extend(lst)
        else:
            lst.sort(key=lambda c: (health[c["url"]].get("ms", 99999), 0 if c.get("quality") else 1))
            working.extend(lst[:max_per])
    write_m3u(OUTPUT / "iptv_working.m3u", working, cfg, epg_url)

    stats = build_stats(channels, matched, health, epg_info, cfg, ok_urls)
    stats["cn"] = build_cn(channels, ok_urls, health, probe, cfg, epg_url, log)
    stats["quality"] = build_quality(channels, health, probe, cfg, epg_url,
                                     skip=args.skip_decode or args.skip_probe or args.skip_health)
    stats["country_playlists"] = build_country_playlists(channels, ok_urls, cfg, epg_url, log)

    # 成人 / 情色：单独生成 iptv_adult*.m3u，不混进主列表
    if cfg.get("adult", {}).get("enabled"):
        try:
            import adult as adult_mod
            stats["adult"] = adult_mod.build_adult(cfg, log, skip_health=args.skip_health)
        except Exception as e:  # noqa: BLE001
            log.warning("adult build failed: %s", e)
            stats["adult"] = {"error": str(e)}

    tmp_stats = OUTPUT / "stats.json.tmp"
    tmp_stats.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp_stats.replace(OUTPUT / "stats.json")
    write_report(OUTPUT / "report.md", stats, cfg)

    log.info("build done in %.0fs: entries=%d working=%d epg=%d cn=%d",
             time.time() - t0, len(channels), len(working), stats["epg"]["matched_channels"],
             stats["cn"]["working_channels"])
    print(json.dumps({k: stats[k] for k in ("entries", "unique_channels", "countries", "epg", "health", "cn", "quality")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()