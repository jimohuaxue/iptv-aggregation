#!/usr/bin/env python3
"""Download M3U playlists, iptv-org metadata and XMLTV EPG sources."""
from __future__ import annotations

import argparse
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, UA, download_file, load_config, make_session, setup_logging  # noqa: E402


def fetch_api(cfg, force, log):
    api = cfg["sources"]["api"]
    for key, url in api.items():
        dest = DATA / f"iptv_org_{key}.json"
        download_file(url, dest, cfg["proxy"], timeout=120, force=force, log=log)


def fetch_m3u(cfg, force, log):
    for src in cfg["sources"]["m3u"] + cfg["sources"].get("m3u_cn", []):
        dest = DATA / "m3u" / f"{src['name']}.m3u"
        try:
            download_file(src["url"], dest, cfg["proxy"], timeout=180, force=force, log=log)
        except Exception as e:  # noqa: BLE001
            log.warning("m3u source %s failed: %s", src["name"], e)


def epgshare_files(cfg, force, log) -> list[str]:
    ecfg = cfg["epg"]["sources"]["epgshare"]
    s = make_session(cfg["proxy"])
    html = s.get(ecfg["index"], timeout=60).text
    files = sorted(set(re.findall(r'href="(epg_ripper_[^"]+\.xml\.gz)"', html)))
    exclude = set(ecfg.get("exclude", []))
    files = [f for f in files if f not in exclude]
    if not files:
        log.warning("epgshare index returned no files (keeping existing cache)")
        existing = DATA / "epgshare"
        return sorted(p.name for p in existing.glob("*.xml.gz")) if existing.exists() else []
    return files


def fetch_epgshare(cfg, force, log):
    ecfg = cfg["epg"]["sources"]["epgshare"]
    files = epgshare_files(cfg, force, log)
    dest_dir = DATA / "epgshare"
    dest_dir.mkdir(parents=True, exist_ok=True)
    # 清理配置里排除的旧文件
    for old in dest_dir.glob("*.xml.gz"):
        if old.name in set(ecfg.get("exclude", [])):
            old.unlink(missing_ok=True)

    def one(name):
        url = ecfg["base"].rstrip("/") + "/" + name
        return name, download_file(
            url, dest_dir / name, cfg["proxy"],
            timeout=cfg["download"]["timeout"], force=force, log=None,
        )

    done = 0
    with ThreadPoolExecutor(max_workers=cfg["download"].get("concurrency", 6)) as ex:
        futs = {ex.submit(one, f): f for f in files}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                fut.result()
                done += 1
                if done % 15 == 0:
                    log.info("epgshare %d/%d", done, len(files))
            except Exception as e:  # noqa: BLE001
                log.warning("epgshare %s failed: %s", name, e)
    log.info("epgshare files ready: %d", len(list(dest_dir.glob("*.xml.gz"))))


def fetch_epg_others(cfg, force, log):
    src = cfg["epg"]["sources"]
    z = src.get("z51zmt", {})
    if z.get("enabled"):
        download_file(z["url"], DATA / "epg_51zmt.xml", cfg["proxy"], force=force, log=log)
    f = src.get("fanmingming", {})
    if f.get("enabled"):
        download_file(f["url"], DATA / "epg_fanmingming.xml", cfg["proxy"], force=force, log=log)
    for x in src.get("epg_extra", []):
        try:
            download_file(x["url"], DATA / x["path"], cfg["proxy"], timeout=240, force=force, log=log)
        except Exception as e:  # noqa: BLE001
            log.warning("epg extra %s failed: %s", x.get("name"), e)
    p = src.get("epg_pw", {})
    if p.get("enabled"):
        for cc in p.get("countries", []):
            url = p["url_template"].format(cc=cc)
            try:
                download_file(url, DATA / f"epg_pw_{cc}.xml", cfg["proxy"], timeout=240, force=force, log=log)
            except Exception as e:  # noqa: BLE001
                log.warning("epg.pw %s failed: %s", cc, e)


def fetch_adult(cfg, force, log):
    acfg = cfg.get("adult", {})
    if not acfg.get("enabled"):
        return
    for src in acfg.get("sources", []):
        try:
            download_file(src["url"], DATA / "adult" / f"{src['name']}.m3u",
                          cfg["proxy"], timeout=120, force=force, log=log)
        except Exception as e:  # noqa: BLE001
            log.warning("adult source %s failed: %s", src["name"], e)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="ignore cache age")
    ap.add_argument("--skip-api", action="store_true")
    ap.add_argument("--skip-m3u", action="store_true")
    ap.add_argument("--skip-epg", action="store_true")
    ap.add_argument("--skip-adult", action="store_true")
    ap.add_argument("--only-epgshare", action="store_true")
    args = ap.parse_args(argv)

    cfg = load_config()
    log = setup_logging("fetch", cfg)
    if not args.skip_api:
        try:
            fetch_api(cfg, args.force, log)
        except Exception as e:  # noqa: BLE001
            log.warning("fetch api failed: %s", e)
    if not args.skip_m3u:
        try:
            fetch_m3u(cfg, args.force, log)
        except Exception as e:  # noqa: BLE001
            log.warning("fetch m3u failed: %s", e)
    if not args.skip_epg:
        try:
            if cfg["epg"]["sources"].get("epgshare", {}).get("enabled", True):
                fetch_epgshare(cfg, args.force, log)
            if not args.only_epgshare:
                fetch_epg_others(cfg, args.force, log)
        except Exception as e:  # noqa: BLE001
            log.warning("fetch epg failed: %s", e)
    if not args.skip_adult:
        fetch_adult(cfg, args.force, log)
    log.info("fetch done")


if __name__ == "__main__":
    main()
