import sys
import logging
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build
import parse_m3u


class Outputs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.out = Path(d.name)
        p = patch.object(build, 'OUTPUT', self.out)
        p.start()
        self.addCleanup(p.stop)
        self.channels = [dict(url='https://example.org/'+u, id='CCTV1.cn', name='CCTV1',
                              country_code='CN', country='China') for u in 'abc']
        self.health = {c['url']: dict(ok=True, ms=20) for c in self.channels}
        self.probes = {c['url']: dict(ok=True, width=1920, height=1080) for c in self.channels}
        self.probes[self.channels[-1]['url']] = dict(err='audio_only', ok=False)
        self.log = logging.getLogger()

    def test_main_filters_do_not_touch_full(self):
        self.assertTrue(hasattr(build, 'tv_urls'))
        urls = build.tv_urls(self.health, self.probes)
        self.assertEqual(len(urls), 2)
        build.write_m3u(self.out/'full.m3u', self.channels, {}, 'guide')
        self.assertEqual(len(parse_m3u.parse_m3u(self.out/'full.m3u')), 3)
        stats = build.build_cn(self.channels, urls, self.health, self.probes, {}, 'guide', self.log)
        self.assertEqual(stats['groups']['央视频道']['working_entries'], 2)
        self.assertEqual(stats['working_entries'], 2)

    def test_backup_order_not_resorted_by_resolution(self):
        rows = build.cn_entries(self.channels, set(self.health), self.probes, self.health)
        rows[0].update(rank=576, order=0)
        rows[1].update(rank=1080, order=1)
        dest = self.out/'backup.m3u'
        build.write_cn_m3u(dest, rows, {}, 'guide')
        self.assertEqual([e['url'] for e in parse_m3u.parse_m3u(dest)], [e['url'] for e in rows])

    def test_backup_keeps_mixed_labels_in_primary_group(self):
        channels = [dict(c, id='JiangsuSatelliteTV.cn', name=name)
                    for c, name in zip(self.channels, ('Jiangsu TV', '江苏卫视'))]
        rows = build.cn_entries(channels, set(self.health), self.probes, self.health)
        self.assertEqual([e['group'] for e in rows], ['地方频道', '卫视频道'])
        plans = build.quality.playlists(rows, self.health, self.probes, {}, {})
        dest = self.out / 'backup.m3u'
        build.write_cn_m3u(dest, plans['iptv_cn_backup'], {}, 'guide')
        entries = parse_m3u.parse_m3u(dest)
        self.assertEqual([(e['url'], e['attrs']['group-title']) for e in entries],
                         [(c['url'], '地方频道') for c in channels])
        self.assertIn('[主]', entries[0]['name'])
        self.assertIn('[备]', entries[1]['name'])

    def test_retire_stale_generated_country_only(self):
        folder = self.out/'countries'
        folder.mkdir()
        for f in ['ZZ.m3u','my.m3u','README']:
            (folder/f).touch()
        build.build_country_playlists(self.channels, set(self.health), {}, 'guide', self.log)
        self.assertEqual({p.name for p in folder.iterdir()}, {'CN.m3u','index.json','my.m3u','README'})
    def test_catalogue_end_to_end(self):
        self.assertTrue(hasattr(build, 'build_quality'))
        import time
        now = int(time.time())
        h = {u: dict(row, ts=now) for u, row in self.health.items()}
        p = {u: dict(row, ts=now) for u, row in self.probes.items()}
        data = self.out / 'data'
        data.mkdir()
        first = self.channels[0]['url']
        (data/'decode.json').write_text(json.dumps({first: dict(ok=True, first_ms=5, span=4, ms=3000,
                                                                  height=1080, width=1920, ts=now)}))
        with patch.object(build, 'DATA', data):
            stats = build.build_quality(self.channels, h, p, {}, 'guide', skip=True)
        self.assertEqual(stats['entries']['iptv_cn_verified'], 1)
        self.assertEqual(stats['entries']['iptv_cn_best'], 1)
        self.assertEqual(stats['entries']['iptv_cn_backup'], 2)
        self.assertEqual(stats['entries']['iptv_stable'], 0)
        self.assertEqual(len(list(self.out.glob('*.m3u'))), 6)
        for f in self.out.glob('*.m3u'):
            self.assertIn('url-tvg="guide"', f.read_text().splitlines()[0])
        self.assertEqual(parse_m3u.parse_m3u(self.out / 'iptv_cn_best.m3u')[0]['url'], first)
