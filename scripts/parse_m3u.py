#!/usr/bin/env python3
"""Parse M3U playlists into a normalised channel list (data/channels.json)."""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    DATA, clean_name, load_config, norm_key, parse_quality, setup_logging, slugify,
)
from epg import CN_ALIASES, SATELLITE_IDS  # noqa: E402
from identity import cctv_id, fuzzy_compatible  # noqa: E402

ATTR_RE = re.compile(r'([A-Za-z0-9_-]+)="([^"]*)"')
EXTINF_PREFIX_RE = re.compile(r"^#EXTINF:[-0-9.]+")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SKIP_NAME_RE = re.compile(r"^【内网】|^\d{8}\s+\d{2}:\d{2}$")
VARIANT_RE = re.compile(r"(50|60)\s*fps|hevc|h\.?265|h\.?264|hdr|杜比|多码率|高清|超清|标清|流畅|蓝光|4k|8k", re.I)
TAIL_RE = re.compile(r"[\s\-_]*(综合|高清|超清|超高清|超|频道|台|中文国际|国际|纪录|记录|粤语|普通话|付费)$")
BRACKET_RE = re.compile(r"[「【（(].*?[」】）)]")
PREFIX_RE = re.compile(r"^(tvb|香港|港台|澳门|台湾|hk|tw)[\s\-_]*", re.I)
NONSTATION_RE = re.compile(r"春晚|游戏|轮播|测试|备用|demo|片花|预告", re.I)

# 港澳台 / CGTN 常见叫法补充
ZH_EXTRA = {
    "CGTN.cn": ["CGTN英语", "CGTN英文"],
    "CGTNRussian.cn": ["CGTN俄语", "CGTN 俄语"],
    "CGTNSpanish.cn": ["CGTN西语", "CGTN西班牙语"],
    "CGTNFrench.cn": ["CGTN法语"],
    "CGTNArabic.cn": ["CGTN阿语", "CGTN阿拉伯语"],
    "CGTNDocumentary.cn": ["CGTN纪录", "CGTN记录", "CGTN纪录频道"],
    "TVBSNews.tw": ["TVBS新闻", "TVBS新闻台"],
    "TVBSAsia.tw": ["TVBS亚洲", "TVBS-亚洲"],
    "TVBSEntertainmentChannel.tw": ["TVBS欢乐台", "TVBS欢乐"],
    "TVBRICSChinese.cn": ["TVBRICS", "TV BRICS", "TVBRICS中文"],
    "Jade.hk": ["翡翠台"],
    "Pearl.hk": ["明珠台"],
    "ViuTV.hk": ["ViuTV中文台"],
    "HOYInfotainment.hk": ["HOY资讯", "HOY资讯台"],
    "HOYTV.hk": ["HOY", "HOY TV"],
    "PhoenixChineseChannel.hk": ["凤凰中文"],
    "PhoenixInfoNewsChannel.hk": ["凤凰资讯"],
    "PhoenixHongKongChannel.hk": ["凤凰香港", "凤凰卫视香港"],
    "PhoenixMoviesChannel.hk": ["凤凰电影", "凤凰电影台", "凤凰卫视电影台"],
    "BeautifulLifeTV.tw": ["人间卫视", "人間衛視"],
    "LotusTV.mo": ["澳门莲花卫视", "莲花卫视"],
    "SETNews.tw": ["三立新闻", "三立新闻台"],
    "SETiNews.tw": ["三立inews", "三立财经", "三立财经台"],
    "SETMetro.tw": ["三立都会台", "三立都会"],
    "SETTaiwan.tw": ["三立台湾台", "三立台湾"],
    "SETInternational.tw": ["三立国际", "三立国际台"],
    "ETTVNews.tw": ["东森新闻", "东森新闻台"],
    "ETTVDrama.tw": ["东森戏剧", "东森戏剧台"],
    "ETTVFinancial.tw": ["东森财经", "东森财经新闻", "东森财经新闻台"],
    "ETTVGlobal.tw": ["东森亚洲", "东森亚洲台"],
    "CTiNews.tw": ["中天新闻", "中天新闻台"],
    "CTiVariety.tw": ["中天综合", "中天综合台"],
    "CTiEntertainment.tw": ["中天娱乐", "中天娱乐台"],
    "FTVNews.tw": ["民视新闻", "民视新闻台"],
    "FTVOne.tw": ["民视第一台"],
    "TTVNews.tw": ["台视新闻"],
    "CTVNewsChannel.tw": ["中视新闻", "中视新闻台"],
    "CTSNews.tw": ["华视新闻", "华视新闻台"],
    "PTS.tw": ["公视", "公共电视"],
    "PTS3.tw": ["公视三台", "公视3台"],
    "DaAi1.tw": ["大爱一台", "大爱"],
}
for _i in range(31, 36):
    ZH_EXTRA[f"RTHKTV{_i}.hk"] = [f"RTHK{_i}", f"港台电视{_i}", f"港台电视{_i}台"]

TW_KEYS = ("台视", "中视", "华视", "民视", "公视", "中天", "三立", "东森", "年代", "非凡", "纬来",
           "八大", "大爱", "客家", "原住民", "tvbs", "镜新闻", "tvbs", "台視", "民視", "華視")
HK_KEYS = ("翡翠台", "明珠台", "tvb", "hoy", "viutv", "rthk", "凤凰", "有线", "now", "港台", "本港台",
           "亚洲电视", "开电视", "无线", "無綫")
MO_KEYS = ("澳视", "澳门", "澳亚", "tdm", "莲花", "蓮花")


def parse_m3u(path: Path):
    """Yield dicts: attrs, name, url, user_agent, referrer, source."""
    entries = []
    cur = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip().lstrip("\ufeff")
            if not line:
                continue
            if line.startswith("#EXTINF"):
                attrs = dict(ATTR_RE.findall(line))
                rest = ATTR_RE.sub("", line)
                rest = EXTINF_PREFIX_RE.sub("", rest).strip()
                name = rest.split(",", 1)[1].strip() if "," in rest else rest.strip()
                cur = {"attrs": attrs, "name": name, "url": None,
                       "user_agent": attrs.get("http-user-agent", ""),
                       "referrer": attrs.get("http-referrer", "")}
            elif line.startswith("#EXTVLCOPT"):
                if cur is not None:
                    if "http-user-agent=" in line:
                        cur["user_agent"] = line.split("=", 1)[1].strip()
                    elif "http-referrer=" in line:
                        cur["referrer"] = line.split("=", 1)[1].strip()
            elif line.startswith("#"):
                continue
            else:
                if cur is not None:
                    cur["url"] = line
                    entries.append(cur)
                    cur = None
    return entries


def load_metadata(log):
    def rd(name):
        p = DATA / f"iptv_org_{name}.json"
        if not p.exists():
            log.warning("metadata missing: %s", p)
            return []
        return json.loads(p.read_text(encoding="utf-8"))

    channels = {c["id"]: c for c in rd("channels")}
    countries = rd("countries")
    categories = rd("categories")
    code_by_name = {c["name"].lower(): c["code"] for c in countries}
    country_by_code = {c["code"]: c for c in countries}
    cat_by_name = {c["name"].lower(): c["id"] for c in categories}
    cat_by_id = {c["id"]: c for c in categories}
    return channels, code_by_name, country_by_code, cat_by_name, cat_by_id


def zh_lookup_keys(s: str) -> list[str]:
    """Candidate normalised keys for a Chinese channel name / short id."""
    s = clean_name(s or "")
    station = cctv_id(s)
    if station:
        return [norm_key(station[:-3])]
    s2 = BRACKET_RE.sub("", s)
    s3 = PREFIX_RE.sub("", s2)
    raw = [s, s2, s3]
    keys = []
    for x in raw:
        keys.extend([norm_key(x), norm_key(VARIANT_RE.sub("", x)), norm_key(TAIL_RE.sub("", x))])
    out = []
    for k in keys:
        if k and k not in out:
            out.append(k)
    return out


def build_zh_alias(channels_meta: dict) -> dict:
    """Chinese name / short id -> iptv-org canonical channel id (CN/HK/MO/TW)."""
    m = {}

    def add(k, cid):
        nk = norm_key(k)
        if nk:
            m.setdefault(nk, cid)

    # Explicit aliases outrank metadata, including ambiguous provincial names.
    for number in (*range(1, 18), "4K", "8K", "Plus1", "Plus2"):
        base = f"CCTV{number}"
        add(base, cctv_id(base))
    for cid, names in CN_ALIASES.items():
        add(cid.split(".")[0], cid)
        for n in names:
            add(n, cid)
    for cid, c in sorted(channels_meta.items()):
        if c.get("country") not in ("CN", "HK", "MO", "TW"):
            continue
        add(cid.split(".")[0], cid)
        add(c.get("name", ""), cid)
        for a in (c.get("alt_names") or []):
            add(a, cid)
            add(PREFIX_RE.sub("", a), cid)
    for cid, names in ZH_EXTRA.items():
        for n in names:
            add(n, cid)
    return m


def build_zh_buckets(alias: dict) -> dict:
    b = defaultdict(list)
    for k, cid in alias.items():
        if len(k) >= 4:
            b[k[:3]].append((k, cid))
    return b


def zh_fuzzy_lookup(keys: list[str], buckets: dict) -> str | None:
    for k in keys:
        if len(k) < 4:
            continue
        for ek, cid in buckets.get(k[:3], ()):
            if ek in SATELLITE_IDS or k in SATELLITE_IDS:
                continue
            if abs(len(ek) - len(k)) > 5 or not fuzzy_compatible(k, ek):
                continue
            shorter, longer = (k, ek) if len(k) <= len(ek) else (ek, k)
            if shorter in longer and len(shorter) >= 4:
                return cid
            if SequenceMatcher(None, k, ek).ratio() >= 0.88:
                return cid
    return None


def infer_region(name: str) -> str:
    n = name.lower()
    if any(k in name for k in MO_KEYS):
        return "MO"
    if any(k in n for k in HK_KEYS) or any(k in name for k in ("凤凰", "翡翠", "明珠")):
        return "HK"
    if any(k in name for k in TW_KEYS):
        return "TW"
    return "CN"


def make_cn_id(name: str, cc: str = "cn") -> str:
    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", BRACKET_RE.sub("", name).lower())
    return f"{slug or 'cnchannel'}.{cc.lower()}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(DATA / "channels.json"))
    args = ap.parse_args(argv)

    cfg = load_config()
    log = setup_logging("parse", cfg)
    channels_meta, code_by_name, country_by_code, cat_by_name, cat_by_id = load_metadata(log)
    include_nsfw = cfg.get("playlist", {}).get("include_nsfw", False)
    zh_alias = build_zh_alias(channels_meta)
    zh_buckets = build_zh_buckets(zh_alias)

    out = []
    seen_urls = set()
    seen_keys = set()
    skipped = Counter()
    m3u_files = sorted((DATA / "m3u").glob("*.m3u"))
    if not m3u_files:
        raise SystemExit("no M3U files in data/m3u — run fetch_sources.py first")

    for path in m3u_files:
        for e in parse_m3u(path):
            url = (e.get("url") or "").strip()
            if not url.lower().startswith(("http://", "https://")):
                skipped["non_http"] += 1
                continue
            if "twitch.tv" in url or "youtube.com" in url or "youtu.be" in url or "facebook.com" in url:
                skipped["web_page"] += 1
                continue
            attrs = e["attrs"]
            raw_name = e["name"]
            if SKIP_NAME_RE.search(raw_name) or "仅局域网" in (attrs.get("x-note") or ""):
                skipped["lan_only"] += 1
                continue
            raw_id = (attrs.get("tvg-id") or "").strip()
            base_id = raw_id.split("@", 1)[0] if raw_id else ""
            meta = channels_meta.get(base_id, {})
            name = clean_name(raw_name)
            if not name:
                name = (attrs.get("tvg-name") or base_id or "").strip()
            if not name:
                skipped["no_name"] += 1
                continue
            if meta.get("is_nsfw") and not include_nsfw:
                skipped["nsfw"] += 1
                continue
            if meta.get("closed"):
                skipped["closed"] += 1
                continue

            group = (attrs.get("group-title") or "").strip()
            if "更新时间" in group:
                skipped["update_entry"] += 1
                continue
            cc = (meta.get("country") or attrs.get("tvg-country") or "").strip().upper()
            if cc in ("中国大陆", "中国", "CHINA"):
                cc = "CN"
            if cc and cc != "INT" and cc not in country_by_code:
                cc = ""
            if not cc and base_id and "." in base_id:
                suffix = base_id.rsplit(".", 1)[-1].lower()
                if suffix == "int":
                    cc = "INT"
                else:
                    cand = "UK" if suffix == "uk" else suffix.upper()
                    if cand in country_by_code:
                        cc = cand
            hkmo_group = "港澳台" in group or "港台" in group
            # 中文源：组名是中文（央视/卫视/地方/港澳台…）基本就是国内列表
            if not cc and group and CJK_RE.search(group) and group != "更新时间":
                cc = "" if hkmo_group else "CN"
            if not cc and group.lower() in code_by_name:
                cc = code_by_name[group.lower()]
            if not cc and (group.lower() == "international" or group.lower() in cat_by_name):
                cc = "INT"

            # 中文台名 / 短 id -> iptv-org 规范 id（合并同一频道的多分辨率/多来源）
            tvg_name = attrs.get("tvg-name", "")
            station = None
            if cc in ("", "CN", "INT"):
                station = cctv_id(name, base_id, tvg_name)
                if not station and CJK_RE.search(name):
                    station = next((SATELLITE_IDS[k] for k in zh_lookup_keys(name) if k in SATELLITE_IDS), None)
            short_zh_id = cc in ("", "INT") and norm_key(base_id) in zh_alias
            if station or cc in ("CN", "HK", "MO", "TW") or hkmo_group or short_zh_id:
                mapped = station
                for cand in (base_id, tvg_name, name):
                    if mapped:
                        break
                    if not cand:
                        continue
                    for k in zh_lookup_keys(cand):
                        if k in zh_alias:
                            mapped = zh_alias[k]
                            break
                if not mapped:
                    mapped = zh_fuzzy_lookup(zh_lookup_keys(name), zh_buckets)
                if mapped:
                    base_id = mapped
                    suf = mapped.rsplit(".", 1)[-1].upper()
                    cc = suf if suf in ("CN", "HK", "MO", "TW") else "CN"
                elif cc in ("CN", "HK", "MO", "TW") or hkmo_group:
                    if hkmo_group and cc not in ("HK", "MO", "TW"):
                        cc = infer_region(name)
                    elif cc == "CN" and any(k in name for k in ("翡翠台", "明珠台", "凤凰", "TVB", "HOY", "ViuTV", "RTHK", "TVBS", "中天", "三立", "东森")):
                        cc = infer_region(name)
                    if not base_id or "." not in base_id or base_id.rsplit(".", 1)[-1].upper() != cc:
                        base_id = make_cn_id(name, cc)

            if not base_id:
                base_id = f"{slugify(name)}.{cc.lower() if cc and cc != 'INT' else 'int'}"

            # 中国电视台筛选：丢掉春晚回放/游戏/轮播/测试这类非频道条目
            if cc in ("CN", "HK", "MO", "TW") and NONSTATION_RE.search(name):
                skipped["non_station"] += 1
                continue

            if cc == "INT":
                cname = "International"
            else:
                cname = country_by_code.get(cc, {}).get("name") or group or "International"
            flag = country_by_code.get(cc, {}).get("flag", "") or ("🌍" if cc == "INT" else "")

            cats = meta.get("categories") or []
            if cats:
                category = cats[0]
            elif group.lower() in cat_by_name:
                category = cat_by_name[group.lower()]
            else:
                category = "general"

            key = (base_id, url)
            if url in seen_urls or key in seen_keys:
                skipped["duplicate"] += 1
                continue
            seen_urls.add(url)
            seen_keys.add(key)

            out.append({
                "id": base_id,
                "raw_id": raw_id,
                "name": name,
                "raw_name": raw_name,
                "quality": parse_quality(raw_name),
                "logo": attrs.get("tvg-logo") or "",
                "country": cname,
                "country_code": cc,
                "flag": flag,
                "category": category,
                "categories": cats,
                "url": url,
                "user_agent": e.get("user_agent") or "",
                "referrer": e.get("referrer") or "",
                "source": path.stem,
            })

    out.sort(key=lambda c: (c["country"], c["name"].lower(), c["quality"], c["url"]))
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    ids = {c["id"] for c in out}
    zh = [c for c in out if c["country_code"] in ("CN", "HK", "MO", "TW")]
    countries = Counter(c["country"] for c in out)
    log.info("entries=%d unique_channels=%d countries=%d zh_entries=%d zh_channels=%d skipped=%s",
             len(out), len(ids), len(countries), len(zh), len({c["id"] for c in zh}), dict(skipped))
    print(f"entries={len(out)} unique_channels={len(ids)} countries={len(countries)} "
          f"zh_entries={len(zh)} zh_channels={len({c['id'] for c in zh})}")
    print("top countries:", countries.most_common(10))
    print("skipped:", dict(skipped))


if __name__ == "__main__":
    main()
