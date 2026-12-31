import json
import logging
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import probe
import build


class ProbeQuality(unittest.TestCase):
    def test_hard_thresholds(self):
        c = dict(url='u', quality='4K')
        self.assertEqual(build.res_info(c, {'u': {'ok': False, 'err': 'no_stream'}}), ('', 0))
        for w, h, ceiling in [(1920, 2160, 2160), (3840, 2100, 2160), (1920, 1072, 1080), (1280, 710, 720)]:
            p = dict(ok=True, width=w, height=h, res='4K')
            self.assertLess(build.res_info(c, {'u': p})[1], ceiling)
        self.assertEqual(build.res_info(c, {'u': dict(ok=True, width=3840, height=2160)})[1], 2160)

    def test_refresh_success_and_evict_orphans(self):
        now = int(time.time())
        urls = ['fresh', 'stale', 'failed']
        with tempfile.TemporaryDirectory() as d, patch.object(probe, 'DATA', Path(d)):
            cache = Path(d) / 'probe.json'
            cache.write_text(json.dumps({'fresh': dict(ok=True, ts=now), 'stale': dict(ok=True, ts=now-90000),
                                         'failed': dict(ok=False, err='timeout', retried=1, ts=now), 'gone': dict(ok=True)}))
            # Exercise real cache and task scheduling; stub just the network call.
            with patch.object(probe, 'probe_one', return_value=dict(ok=True, width=1920, height=1080)) as run:
                rows = probe.probe_cn({'probe': {'max_age_hours': 24}},
                                      [dict(url=u, country_code='CN') for u in urls],
                                      {u: {'ok': True} for u in urls}, logging.getLogger())
                self.assertEqual([a.args[0] for a in run.await_args_list], ['stale'])
                self.assertEqual(set(rows), set(urls))
                self.assertGreaterEqual(rows['stale']['ts'], now)
                self.assertEqual(rows, json.loads(cache.read_text()))
    def test_empty_cache_persisted(self):
        with tempfile.TemporaryDirectory() as d, patch.object(probe, 'DATA', Path(d)):
            self.assertEqual(probe.probe_cn({}, [], {}, logging.getLogger()), {})
            self.assertEqual(json.loads((Path(d) / 'probe.json').read_text()), {})
    def test_media_inputs_and_ua(self):
        import asyncio
        valid = probe.media_args({'user_agent': 'Demo', 'referrer': 'https://example.org/'})
        self.assertIn('Demo', valid)
        self.assertIn('https://example.org/', valid)
        self.assertNotIn('-user_agent', probe.media_args({'user_agent': 'A\r\nInvalid: 1'}))
        self.assertEqual(asyncio.run(probe.probe_one('file:///dev/null', 1)).get('err'), 'non_public')

    def test_sandbox_startup_failure_aborts_before_network(self):
        import asyncio
        with patch.object(probe, 'public_input', return_value=True), \
             patch.object(probe, 'direct_env', side_effect=RuntimeError('guard failed')):
            with self.assertRaisesRegex(RuntimeError, 'guard failed'):
                asyncio.run(probe.probe_one('http://example.org/a', 5))

    def test_http_disallows_non_public_targets(self):
        import healthcheck
        self.assertTrue(hasattr(healthcheck, 'public_host'))
        for host in ('localhost', '127.0.0.1', '169.254.169.254', '::1', '192.168.1.1', '224.0.0.1'):
            self.assertFalse(healthcheck.public_host(host))
        self.assertTrue(healthcheck.public_host('example.org'))
