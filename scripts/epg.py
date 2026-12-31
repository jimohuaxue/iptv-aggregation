#!/usr/bin/env python3
"""Match channels to XMLTV EPG sources and build a trimmed, merged epg.xml."""
from __future__ import annotations

import argparse
import gzip
import json
import re
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    DATA, OUTPUT, load_config, norm_key, open_maybe_gz, setup_logging,
)
from identity import cctv_id, fuzzy_compatible  # noqa: E402

# ---------- Chinese channel aliases (iptv-org id -> Chinese EPG names) ----------
PROVINCE_ZH = {
    "anhui": "安徽", "beijing": "北京", "chongqing": "重庆", "fujian": "福建",
    "gansu": "甘肃", "guangdong": "广东", "guangxi": "广西", "guizhou": "贵州",
    "hainan": "海南", "hebei": "河北", "heilongjiang": "黑龙江", "henan": "河南",
    "hubei": "湖北", "hunan": "湖南", "innermongolia": "内蒙古", "neimonggol": "内蒙古",
    "jiangsu": "江苏", "jiangxi": "江西", "jilin": "吉林", "liaoning": "辽宁",
    "ningxia": "宁夏", "qinghai": "青海", "shaanxi": "陕西", "shandong": "山东",
    "shanghai": "上海", "shanxi": "山西", "sichuan": "四川", "tianjin": "天津",
    "tibet": "西藏", "xizang": "西藏", "xinjiang": "新疆", "yunnan": "云南",
    "zhejiang": "浙江", "shenzhen": "深圳", "xiamen": "厦门", "qingdao": "青岛",
    "dalian": "大连", "ningbo": "宁波", "guangzhou": "广州", "hangzhou": "杭州",
    "nanjing": "南京", "suzhou": "苏州", "wuhan": "武汉", "changsha": "长沙",
}
CN_ALIASES = {
    "DragonTV.cn": ["东方卫视"],
    "DragonTVInternational.cn": ["东方卫视国际"],
    "FujianSoutheastTV.cn": ["东南卫视"],
    "FujianStraitsTV.cn": ["海峡卫视"],
    "BingtuanSatelliteTV.cn": ["兵团卫视"],
    "KangbaTV.cn": ["康巴卫视"],
    "YanbianSatelliteTV.cn": ["延边卫视"],
    "XizangTVChinese.cn": ["西藏卫视"],
    "XizangTVTibetan.cn": ["西藏卫视藏语"],
    "NeiMonggolTV.cn": ["内蒙古卫视"],
    "XinjiangTV1.cn": ["新疆卫视"],
    "XinjiangTV2.cn": ["新疆卫视维吾尔语"],
    "XinjiangTV3.cn": ["新疆卫视哈萨克语"],
    "HunanTV.cn": ["湖南卫视"],
    "GuangdongSatelliteTV.cn": ["广东卫视"],
    "GuizhouTV.cn": ["贵州卫视"],
    "HebeiTV.cn": ["河北卫视"],
    "HeilongjiangTV.cn": ["黑龙江卫视"],
    "JiangxiTV.cn": ["江西卫视"],
    "LiaoningTV.cn": ["辽宁卫视"],
    "QinghaiTV.cn": ["青海卫视"],
    "SichuanSatelliteTV.cn": ["四川卫视"],
    "TianjinTV.cn": ["天津卫视"],
    "XiamenStarTVChina.cn": ["厦门卫视"],
    "ChongqingSatelliteTV.cn": ["重庆卫视"],
    "AnhuiSatelliteTV.cn": ["安徽卫视"],
    "BeijingSatelliteTV.cn": ["北京卫视"],
    "GansuSatelliteTV.cn": ["甘肃卫视"],
    "GuangxiTV.cn": ["广西卫视"],
    "HainanSatelliteTV.cn": ["海南卫视"],
    "HenanTVSatellite.cn": ["河南卫视"],
    "HubeiSatelliteTV.cn": ["湖北卫视"],
    "JiangsuSatelliteTV.cn": ["江苏卫视"],
    "JilinSatelliteTV.cn": ["吉林卫视"],
    "NingxiaSatelliteChannel.cn": ["宁夏卫视"],
    "ShaanxiSatelliteTV.cn": ["陕西卫视"],
    "ShandongSatelliteTV.cn": ["山东卫视"],
    "ShanxiTV.cn": ["山西卫视"],
    "ShenzhenSatelliteTV.cn": ["深圳卫视"],
    "YunnanSatelliteTV.cn": ["云南卫视"],
    "ZhejiangSatelliteTV.cn": ["浙江卫视"],
    "CETV1.cn": ["中国教育电视台", "CETV1"],
    "CETV2.cn": ["中国教育电视台", "CETV2"],
    "CETV3.cn": ["中国教育电视台", "CETV3"],
    "CCTV4Asia.cn": ["CCTV4", "CCTV4亚洲"],
    "CCTV4Europe.cn": ["CCTV4EUO", "CCTV4欧洲"],
    "CCTV4America.cn": ["CCTV4AME", "CCTV4美洲"],
    "CCTV5Plus.cn": ["CCTV5+", "CCTV5Plus"],
}
SATELLITE_IDS = {norm_key(n): cid for cid, names in CN_ALIASES.items() for n in names if "卫视" in n}
COUNTRY_SUFFIX_ALIAS = {"GB": "uk", "US": "us"}

T_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?\s*([+-]\d{4})?")


def xmltv_ts(s: str) -> float | None:
    m = T_RE.match((s or "").strip())
    if not m:
        return None
    y, mo, d, h, mi, se, tz = m.groups()
    tz = tz or "+0000"
    sign = 1 if tz[0] == "+" else -1
    off = timezone(sign * timedelta(hours=int(tz[1:3]), minutes=int(tz[3:5])))
    try:
        return datetime(int(y), int(mo), int(d), int(h), int(mi), int(se or 0), tzinfo=off).timestamp()
    except ValueError:
        return None


def tag_of(el) -> str:
    return el.tag.rsplit("}", 1)[-1]


def collect_sources(cfg, log) -> list[dict]:
    """Return list of EPG source descriptors."""
    ecfg = cfg["epg"]["sources"]
    sources = []

    es = ecfg.get("epgshare", {})
    if es.get("enabled", True):
        d = DATA / "epgshare"
        files = sorted(d.glob("*.xml.gz")) if d.exists() else []
        for p in files:
            sources.append({"name": f"epgshare:{p.name}", "path": p,
                            "priority": es.get("priority", 10),
                            "scope": "global", "country": ""})
        log.info("epgshare sources: %d", len(files))

    z = ecfg.get("z51zmt", {})
    if z.get("enabled"):
        p = DATA / "epg_51zmt.xml"
        if p.exists():
            sources.append({"name": "51zmt", "path": p, "priority": z.get("priority", 5),
                            "scope": "country", "country": "CN"})

    f = ecfg.get("fanmingming", {})
    if f.get("enabled"):
        p = DATA / "epg_fanmingming.xml"
        if p.exists():
            sources.append({"name": "fanmingming", "path": p, "priority": f.get("priority", 20),
                            "scope": "country", "country": "CN"})

    pw = ecfg.get("epg_pw", {})
    if pw.get("enabled"):
        for cc in pw.get("countries", []):
            p = DATA / f"epg_pw_{cc}.xml"
            if p.exists() and p.stat().st_size > 1000:
                sources.append({"name": f"epg.pw:{cc}", "path": p,
                                "priority": pw.get("priority", 30),
                                "scope": "country", "country": cc.upper()})

    for x in ecfg.get("epg_extra", []):
        p = DATA / x["path"]
        if p.exists() and p.stat().st_size > 1000:
            sources.append({"name": x["name"], "path": p,
                            "priority": x.get("priority", 25),
                            "scope": "country", "country": x.get("country", "CN").upper(),
                            "scan_all": True})
    return sources


def iter_epg_channels(path: Path, scan_all: bool = False):
    """Yield (channel_id, [display names]); stop at the first programme unless scan_all
    (some XMLTV files, e.g. 112114 pp.xml, interleave channels and programmes)."""
    with open_maybe_gz(path) as f:
        for event, el in ET.iterparse(f, events=("end",)):
            t = tag_of(el)
            if t == "channel":
                cid = el.get("id") or ""
                names = [(c.text or "").strip() for c in el if tag_of(c) == "display-name"]
                yield cid, [n for n in names if n]
                el.clear()
            elif t == "programme":
                if scan_all:
                    el.clear()
                    continue
                break


def build_index(sources, log):
    """alias: key -> list of (priority, src_idx, ch_id)
    fuzzy: bucket -> list of (key, src_idx, ch_id)"""
    alias = defaultdict(list)
    fuzzy = defaultdict(list)
    total = 0
    t0 = time.time()
    for si, src in enumerate(sources):
        try:
            for cid, names in iter_epg_channels(src["path"], src.get("scan_all", False)):
                total += 1
                # Fold before norm_key loses full-width '+' or joins FPS to the number.
                # Never index a single guide under conflicting CCTV identities.
                station = None
                if src.get("country") == "CN":
                    for label in [*names, cid]:
                        station = cctv_id(label, cid)
                        if station:
                            break
                if station:
                    keys = {norm_key(station[:-3])}
                else:
                    keys = {norm_key(cid)} | {norm_key(n) for n in names}
                for k in keys:
                    if not k:
                        continue
                    alias[k].append((src["priority"], si, cid))
                    if len(k) >= 3:
                        bucket = k[:2] if re.search(r"[\u4e00-\u9fff]", k) else k[:4]
                        fuzzy[bucket].append((k, si, cid))
        except Exception as e:  # noqa: BLE001
            log.warning("index failed %s: %s", src["name"], e)
        if (si + 1) % 20 == 0:
            log.info("indexed %d/%d sources, %d channels (%.0fs)", si + 1, len(sources), total, time.time() - t0)
    log.info("EPG channel index: %d channels, %d keys, %d fuzzy buckets (%.0fs)",
             total, len(alias), len(fuzzy), time.time() - t0)
    return alias, fuzzy


def acceptable(ch: dict, src: dict, ch_id: str) -> bool:
    """Reject cross-country false positives for global sources."""
    if src["scope"] == "country":
        return ch.get("country_code", "").upper() == src["country"].upper()
    cc = ch.get("country_code", "").upper()
    if not cc or cc == "INT":
        return True
    suffix = COUNTRY_SUFFIX_ALIAS.get(cc, cc.lower())
    low = ch_id.lower()
    # epgshare 有些文件用 us2/ca2/jp2 之类的后缀
    return low.endswith("." + suffix) or bool(
        re.search(r"\." + re.escape(suffix) + r"\d*(\.|$)", low)
    )


def _match_keys(ch, meta_alt):
    cid = ch["id"]
    cn = ch.get("country_code", "").upper() == "CN"
    station = cctv_id(cid) if cn else None
    if station:
        # Conflicting stream names, provider ordinals and alt_names cannot
        # override an already resolved CCTV identity (even on a higher-priority feed).
        return [(norm_key(station), 1), (norm_key(station[:-3]), 1),
                *((norm_key(a), 3) for a in CN_ALIASES.get(station, ()))]

    keys = []
    raw = ch.get("raw_id")
    # A satellite resolved from its name can still carry another station's tvg-id.
    if raw and not (cn and (raw.isdigit() or cid in SATELLITE_IDS.values())):
        keys.append((raw.lower(), 0))
    keys.extend([(norm_key(cid), 1), (norm_key(ch["name"]), 2)])
    keys.extend((norm_key(a), 3) for a in meta_alt.get(cid, ()))
    keys.extend((norm_key(a), 3) for a in CN_ALIASES.get(cid, ()))
    if cn:
        keys.append((norm_key(cid.split(".")[0]), 4))
        keys = [(k, strength) for k, strength in keys if SATELLITE_IDS.get(k, cid) == cid]
    return keys


def match_channels(channels: list[dict], alias, fuzzy, meta_alt: dict, log):
    """Keep the best evidence across all streams of a channel, not the last row."""
    winners = {}
    t0 = time.time()
    for i, ch in enumerate(channels):
        cid = ch["id"]
        keys = _match_keys(ch, meta_alt)

        # All streams of a station compete under the same rank. Any exact
        # match beats fuzzy; ties use source priority then stable identifiers.
        best = winners.get(cid)  # (fuzzy, priority, strength, -ratio, src_idx, ch_id)
        for k, strength in keys:
            if not k:
                continue
            for priority, si, ech in alias.get(k, ()):
                if best is not None and not best[0] and priority > best[1]:
                    continue
                src = _SOURCES[si]
                if not acceptable(ch, src, ech):
                    continue
                cand = (False, priority, strength, 0.0, si, ech)
                if best is None or cand < best:
                    best = cand
        if best is None or best[0]:
            # fuzzy: containment / high similarity, only within country-compatible sources
            for k, _strength in keys:
                if len(k) < 3:
                    continue
                bucket = k[:2] if re.search(r"[\u4e00-\u9fff]", k) else k[:4]
                for ek, si, ech in fuzzy.get(bucket, ()):
                    src = _SOURCES[si]
                    if not acceptable(ch, src, ech):
                        continue
                    if ek in SATELLITE_IDS or k in SATELLITE_IDS:
                        continue
                    # epgshare `.us2`, `.ca2`, etc. are country designators,
                    # not station numbers. Only strip them on the ID key.
                    station_key = ek
                    if src["scope"] == "global" and ek == norm_key(ech):
                        station_key = norm_key(re.sub(r"\.[a-zA-Z]{2}\d+$", "", ech))
                    if not fuzzy_compatible(k, station_key):
                        continue
                    shorter, longer = (k, ek) if len(k) <= len(ek) else (ek, k)
                    ratio = 0.0
                    if shorter in longer and len(shorter) >= 3:
                        ratio = 0.93
                    elif abs(len(k) - len(ek)) <= 4:
                        ratio = SequenceMatcher(None, k, ek).ratio()
                    if ratio >= 0.88:
                        cand = (True, src["priority"], 5, -ratio, si, ech)
                        if best is None or cand < best:
                            best = cand
        if best is not None:
            winners[cid] = best
        if (i + 1) % 2000 == 0:
            log.info("matched %d/%d channels (%.0fs)", i + 1, len(channels), time.time() - t0)
    matched = {}
    for cid, (_, priority, strength, _, si, ech) in sorted(winners.items()):
        matched[cid] = {"src": si, "ch_id": ech, "priority": priority,
                        "strength": strength, "source": _SOURCES[si]["name"]}
    log.info("EPG matched %d/%d channels (%.0fs)", len(matched), len(channels), time.time() - t0)
    return matched


_SOURCES: list[dict] = []


def write_epg(channels, matched, cfg, out_path: Path, log):
    ecfg = cfg["epg"]
    now = time.time()
    win_start = now - ecfg.get("hours_back", 6) * 3600
    win_end = now + ecfg.get("hours_ahead", 48) * 3600
    desc_max = ecfg.get("desc_max", 240) if ecfg.get("include_desc", True) else 0

    ch_by_id = {}
    for c in channels:
        ch_by_id.setdefault(c["id"], c)

    # src_idx -> {epg_channel_id: [our ids]}
    need = defaultdict(lambda: defaultdict(list))
    for our_id, m in matched.items():
        need[m["src"]][m["ch_id"]].append(our_id)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".xml.tmp")
    body_tmp = out_path.with_suffix(".body.tmp")
    stats = Counter()
    written_ids = set()
    f = open(body_tmp, "w", encoding="utf-8")

    seen = set()
    for si, cmap in need.items():
        src = _SOURCES[si]
        got = 0
        try:
            with open_maybe_gz(src["path"]) as fh:
                for event, el in ET.iterparse(fh, events=("end",)):
                    t = tag_of(el)
                    if t == "channel":
                        el.clear()
                        continue
                    if t != "programme":
                        continue
                    ech = el.get("channel") or ""
                    ours = cmap.get(ech)
                    if ours:
                        start_s = el.get("start") or ""
                        stop_s = el.get("stop") or ""
                        st = xmltv_ts(start_s)
                        sp = xmltv_ts(stop_s)
                        if st is not None and st <= win_end and (sp is None or sp >= win_start):
                            body = []
                            for tag in ("title", "sub-title", "desc", "category", "episode-num"):
                                for child in el:
                                    if tag_of(child) != tag:
                                        continue
                                    text = (child.text or "").strip()
                                    if tag == "desc" and desc_max:
                                        text = text[:desc_max]
                                    if not text:
                                        continue
                                    lang = child.get("lang")
                                    attr = f' lang="{escape(lang, {chr(34): "&quot;"})}"' if lang else ""
                                    body.append(f"<{tag}{attr}>{escape(text)}</{tag}>")
                            if not body:
                                el.clear()
                                continue
                            for our_id in ours:
                                key = (our_id, start_s)
                                if key in seen:
                                    continue
                                seen.add(key)
                                f.write(f'<programme start="{escape(start_s)}" stop="{escape(stop_s)}" channel="{escape(our_id)}">')
                                f.write("".join(body))
                                f.write("</programme>\n")
                                written_ids.add(our_id)
                                got += 1
                    el.clear()
        except Exception as e:  # noqa: BLE001
            log.warning("EPG write failed for %s: %s", src["name"], e)
        stats[src["name"]] = got
        log.info("EPG programmes from %s: %d", src["name"], got)

    f.close()
    # 只输出真正有节目的频道
    with open(tmp, "wb") as out:
        head = ['<?xml version="1.0" encoding="UTF-8"?>\n',
                '<!DOCTYPE tv SYSTEM "xmltv.dtd">\n',
                f'<tv generator-info-name="iptv-aggregation" generator-info-url="{escape(cfg["serve"]["public_url"])}">\n']
        for our_id in sorted(written_ids):
            c = ch_by_id.get(our_id, {"name": our_id, "logo": "", "country_code": ""})
            lang = ' lang="zh"' if c.get("country_code") == "CN" else ""
            logo = f'<icon src="{escape(c["logo"], {chr(34): "&quot;"})}"/>' if c.get("logo") else ""
            head.append(f'<channel id="{escape(our_id)}"><display-name{lang}>{escape(c["name"])}</display-name>{logo}</channel>\n')
        out.write("".join(head).encode("utf-8"))
        with open(body_tmp, "rb") as bi:
            shutil.copyfileobj(bi, out, 1024 * 256)
        out.write(b"</tv>\n")
    body_tmp.unlink(missing_ok=True)
    tmp.replace(out_path)

    # gzip copy
    gz_path = out_path.with_suffix(".xml.gz")
    with open(out_path, "rb") as fi, gzip.open(gz_path, "wb", compresslevel=9) as fo:
        shutil.copyfileobj(fi, fo, 1024 * 256)

    log.info("EPG written: %s (%d channels, %d programmes, %.1f MB), gz %.1f MB",
             out_path.name, len(written_ids), sum(stats.values()),
             out_path.stat().st_size / 1048576, gz_path.stat().st_size / 1048576)
    return {"channels": len(written_ids), "programmes": sum(stats.values()),
            "bytes": out_path.stat().st_size, "gz_bytes": gz_path.stat().st_size,
            "by_source": dict(stats), "written_ids": sorted(written_ids)}


def build_epg(cfg, channels, log):
    global _SOURCES
    _SOURCES = collect_sources(cfg, log)
    if not _SOURCES:
        log.warning("no EPG sources available")
        return {"channels": 0, "programmes": 0, "matched": {}}
    meta_alt = {}
    p = DATA / "iptv_org_channels.json"
    if p.exists():
        for c in json.loads(p.read_text(encoding="utf-8")):
            meta_alt[c["id"]] = c.get("alt_names") or []
    alias, fuzzy = build_index(_SOURCES, log)
    matched = match_channels(channels, alias, fuzzy, meta_alt, log)
    info = write_epg(channels, matched, cfg, OUTPUT / "epg.xml", log)
    info["matched"] = matched
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--channels", default=str(DATA / "channels.json"))
    args = ap.parse_args(argv)
    cfg = load_config()
    log = setup_logging("epg", cfg)
    channels = json.loads(Path(args.channels).read_text(encoding="utf-8"))
    info = build_epg(cfg, channels, log)
    # coverage summary
    ids = {c["id"] for c in channels}
    cov = len(set(info.get("matched", {})) & ids)
    print(f"matched={cov}/{len(ids)} programmes={info['programmes']} size={info['bytes']/1048576:.1f}MB")
    cov_by_country = Counter()
    tot_by_country = Counter()
    for c in channels:
        tot_by_country[c["country"]] += 1
        if c["id"] in info.get("matched", {}):
            cov_by_country[c["country"]] += 1
    rows = sorted(((k, cov_by_country[k], v) for k, v in tot_by_country.items()), key=lambda r: -r[2])[:15]
    for name, c_, t_ in rows:
        print(f"  {name:24s} {c_:4d}/{t_:4d}")
    (DATA / "epg_match.json").write_text(json.dumps(info.get("matched", {}), ensure_ascii=False), encoding="utf-8")
    (DATA / "epg_stats.json").write_text(json.dumps(
        {k: v for k, v in info.items() if k != "matched"}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
