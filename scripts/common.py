"""Shared helpers for the IPTV aggregator."""
from __future__ import annotations

import gzip
import logging
import os
import re
import sys
import time
from functools import lru_cache
from pathlib import Path

import requests
import yaml

try:  # 繁转简，方便匹配港澳台频道的中文名
    import opencc

    _t2s = opencc.OpenCC("t2s").convert
except Exception:  # noqa: BLE001
    def _t2s(s: str) -> str:
        return s

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUTPUT = ROOT / "output"
LOGS = ROOT / "logs"

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CJK_RE = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
KEY_STRIP_RE = re.compile(rf"[^a-z0-9+{CJK_RE}]")
# 名字里的画质/状态标注: (720p) (1080i) [Geo-blocked] [Not 24/7] ...
TAG_RE = re.compile(
    r"\s*[\(\[]\s*(?:\d{3,4}[pi]|4K|8K|HD|SD|FHD|UHD|Geo-blocked|Not 24/7|Offline|Testing|Backup)[^\)\]]*[\)\]]",
    re.I,
)
MARK_RE = re.compile(r"[ⓈⓉ]\s*$")


def _deep_merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: str | os.PathLike | None = None) -> dict:
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    # 本地覆盖（不进 git）：放个人部署的 IP / 代理 / 成人源等
    local = ROOT / "config.local.yaml"
    if local.exists():
        cfg = _deep_merge(cfg, yaml.safe_load(local.read_text(encoding="utf-8")) or {})
    cfg["proxy"] = os.environ.get("IPTV_PROXY", cfg.get("proxy") or "").strip() or None
    # 公网/CI 部署时可用环境变量覆盖写进 M3U 的 EPG 地址
    pub = os.environ.get("IPTV_PUBLIC_URL", "").strip()
    if pub:
        cfg.setdefault("serve", {})["public_url"] = pub.rstrip("/")
    cfg["_root"] = ROOT
    return cfg


def setup_logging(name: str, cfg: dict | None = None) -> logging.Logger:
    LOGS.mkdir(parents=True, exist_ok=True)
    level = os.environ.get("IPTV_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    log = logging.getLogger(name)
    if not log.handlers:
        fh = logging.FileHandler(LOGS / "aggregator.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        log.addHandler(fh)
    return log


def norm_key(s: str) -> str:
    """Normalise an id/name for matching: lowercase, t2s, keep letters/digits/CJK/+ only."""
    return _norm_cached((s or "").lower())


@lru_cache(maxsize=300000)
def _norm_cached(s: str) -> str:
    try:
        s = _t2s(s)
    except Exception:  # noqa: BLE001
        pass
    return KEY_STRIP_RE.sub("", s)


def clean_name(name: str) -> str:
    s = TAG_RE.sub("", name or "")
    s = MARK_RE.sub("", s)
    s = re.sub(r"[\u24b6-\u24e9]\s*$", "", s).strip()  # Free-TV 的 Ⓐ..Ⓩ 标记
    s = re.sub(r"\s+", " ", s).strip()
    return s or (name or "").strip()


def parse_quality(name: str) -> str:
    s = name or ""
    if re.search(r"\b8K\b", s, re.I):
        return "8K"
    if re.search(r"\b(4K|2160p|UHD)\b", s, re.I):
        return "4K"
    m = re.search(r"\b(1080p|1080i|720p|576p|480p)\b", s, re.I)
    if m:
        return m.group(1).lower()
    m = re.search(r"\((\d{3,4}[pi])\)", s, re.I)
    if m:
        return m.group(1).lower()
    if re.search(r"高清|超清|\bHD\b", s):
        return "HD"
    return ""


def slugify(s: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "", (s or "").title())
    return s or "channel"


def make_session(proxy: str | None, retries: int = 3) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept": "*/*"})
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    return s


def download_file(
    url: str,
    dest: Path,
    proxy: str | None,
    timeout: int = 180,
    retries: int = 3,
    max_age_hours: float = 12,
    force: bool = False,
    log: logging.Logger | None = None,
) -> bool:
    """Download url -> dest with cache + retries. Returns True when fresh."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not force and dest.exists() and dest.stat().st_size > 0:
        age_h = (time.time() - dest.stat().st_mtime) / 3600
        if age_h < max_age_hours:
            if log:
                log.debug("cache hit %s (%.1fh)", dest.name, age_h)
            return False
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            s = make_session(proxy)
            with s.get(url, timeout=timeout, stream=True, allow_redirects=True) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1024 * 128):
                        if chunk:
                            f.write(chunk)
            if tmp.stat().st_size == 0:
                raise IOError("empty response")
            tmp.replace(dest)
            if log:
                log.info("downloaded %s (%.1f MB)", dest.name, dest.stat().st_size / 1048576)
            return True
        except Exception as e:  # noqa: BLE001
            last_err = e
            if log:
                log.warning("download failed (%d/%d) %s: %s", attempt, retries, url, e)
            time.sleep(min(2 * attempt, 8))
    if tmp.exists():
        tmp.unlink(missing_ok=True)
    raise RuntimeError(f"failed to download {url}: {last_err}")


def open_maybe_gz(path: str | os.PathLike):
    path = str(path)
    if path.endswith(".gz"):
        return gzip.open(path, "rb")
    return open(path, "rb")


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
