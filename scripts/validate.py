"""Fail closed before publishing generated public subscriptions."""
import gzip
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict

from common import DATA, OUTPUT, load_config
from parse_m3u import parse_m3u
from probe import measured_size
from quality import recent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_id(name, cid):
    # Independent invariants: these should catch regressions in the parser itself.
    for label, target in [('江苏卫视', 'JiangsuSatelliteTV.cn'), ('浙江卫视', 'ZhejiangSatelliteTV.cn')]:
        if name.split(' [')[0] == label:
            require(cid == target, 'wrong satellite identity: ' + label)
    m = re.match(r'^CCTV[ -]?0?(1[0-7]|[1-9])(?![0-9])\s*(K|[+＋]|plus)?', name, re.I)
    if not m:
        return
    num, variant = m[1], (m[2] or '').lower()
    if num == '5' and '体育赛事' in name:
        variant = 'plus'
    if num == '4' and not variant:
        require(cid in {'CCTV4Asia.cn', 'CCTV4Europe.cn', 'CCTV4America.cn'}, 'CCTV-4 identity mismatch')
    else:
        suffix = ('K' if variant == 'k' else 'Plus') if variant else ''
        require(cid == f'CCTV{num}{suffix}.cn', 'CCTV identity mismatch: ' + num + suffix)


def check_guide(path, ids):
    channels, written = set(), set()
    programmes = 0
    schedules = defaultdict(list)
    for _, el in ET.iterparse(path):
        if el.tag == 'channel':
            channels.add(el.get('id'))
            el.clear()
        elif el.tag == 'programme':
            cid = el.get('channel')
            written.add(cid)
            programmes += 1
            if cid in ('CCTV5.cn', 'CCTV5Plus.cn'):
                schedules[cid].append((el.get('start'), el.get('stop'), el.findtext('title')))
            el.clear()
    require(channels and channels == written and channels <= ids, 'empty guide or orphan EPG mapping')
    a, b = schedules['CCTV5.cn'], schedules['CCTV5Plus.cn']
    require(len(a) < 5 or sorted(a) != sorted(b), 'CCTV5 and CCTV5+ identical schedules')
    return len(channels), programmes

def check_tier(name, url, probe, decoded):
    rank = {'iptv_cn_hd': 720, 'iptv_cn_1080p': 1080, 'iptv_cn_4k': 2160,
            'iptv_cn_4k_verified': 2160}.get(name, 0)
    require(measured_size(probe.get(url))[1] >= rank, name + ': resolution too low')
    if name.endswith('_verified') or name == 'iptv_stable':
        require(decoded.get(url, {}).get('ok'), name + ': missing successful decode')
        require(measured_size(decoded[url])[1] >= rank, name + ': decoded resolution too low')


def main():
    cfg = load_config()
    guide = cfg['serve']['public_url'].rstrip('/') + '/epg.xml'
    stats = json.loads((OUTPUT / 'stats.json').read_text())
    now = int(time.time())
    health = json.loads((DATA / 'health.json').read_text())
    probe = json.loads((DATA / 'probe.json').read_text())
    decode_path = DATA / 'decode.json'
    decoded = recent(json.loads(decode_path.read_text()) if decode_path.exists() else {},
                     now, cfg['quality']['max_age_hours'])
    selected = stats['quality']['entries']
    expected = {'iptv_best', 'iptv_cn_best', 'iptv_cn_backup', 'iptv_cn_verified',
                'iptv_cn_4k_verified', 'iptv_stable'}
    require(expected == set(selected), 'incomplete quality outputs')
    names = ['iptv', 'iptv_working', 'iptv_cn', 'iptv_cn_hd', 'iptv_cn_1080p', 'iptv_cn_4k', *sorted(selected)]
    ids, full = set(), set()
    lists = {}
    for name in names:
        path = OUTPUT / (name + '.m3u')
        with path.open(encoding='utf-8') as f:
            header = f.readline()
        require(header.startswith('#EXTM3U') and f'url-tvg="{guide}"' in header and
                f'x-tvg-url="{guide}"' in header, name + ': wrong guide URL')
        rows = parse_m3u(path)
        if name in ('iptv', 'iptv_working', 'iptv_cn', 'iptv_cn_best', 'iptv_best'):
            require(rows, 'empty ' + name)
        if name in selected:
            require(len(rows) == selected[name], name + ': stats mismatch')
        counts = Counter()
        lists[name] = set()
        for row in rows:
            cid, u = html.unescape(row['attrs']['tvg-id']), row['url']
            counts[cid] += 1
            lists[name].add(u)
            if name == 'iptv':
                ids.add(cid)
                full.add((cid, u))
                continue
            require((cid, u) in full and health.get(u, {}).get('ok'), name + ': not in healthy inputs')
            require(probe.get(u, {}).get('err') != 'audio_only', name + ': audio only')
            if name.startswith('iptv_cn'):
                check_id(row['name'], cid)
            check_tier(name, u, probe, decoded)
        require(len(rows) == len(lists[name]), name + ': duplicate URL')
        if name.endswith('_best') or name == 'iptv_stable':
            require(max(counts.values(), default=0) <= 1, name + ': duplicate IDs')
        if name == 'iptv_cn_backup':
            require(max(counts.values(), default=0) <= 2, name + ': too many alternatives')
    require(lists['iptv_cn_best'] <= lists['iptv_cn_backup'] <= lists['iptv_cn'], 'inconsistent backups')
    require(lists['iptv_cn_4k_verified'] <= lists['iptv_cn_verified'] <= lists['iptv_cn'], 'inconsistent verified lists')
    if cfg['quality']['enabled']:
        require(lists['iptv_cn_verified'], 'no video passed the decoder check')
    for path in OUTPUT.glob('iptv_adult*.m3u'):
        require(not (lists['iptv'] & {e['url'] for e in parse_m3u(path)}), 'adult overlap')
    countries = OUTPUT / 'countries'
    require({e['code'] for e in json.loads((countries / 'index.json').read_text())} ==
            {p.stem for p in countries.glob('*.m3u') if re.fullmatch(r'[A-Z]{2}|INT', p.stem)}, 'stale countries')
    result = check_guide(OUTPUT / 'epg.xml', ids)
    require(result == (stats['epg']['matched_channels'], stats['epg']['programmes']), 'guide counts differ')
    with gzip.open(OUTPUT / 'epg.xml.gz') as a, (OUTPUT / 'epg.xml').open('rb') as b:
        while True:
            block = a.read(65536)
            require(block == b.read(65536), 'compressed guide differs')
            if not block:
                break
    print('Validated', {k: len(v) for k, v in lists.items()}, 'guide:', result)


if __name__ == '__main__':
    main()
