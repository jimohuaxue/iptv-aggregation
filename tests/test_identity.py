"""Offline playlist and XMLTV identity regressions; no production data or logs."""
import contextlib
import io
import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import epg
import parse_m3u as parser

LOG = logging.getLogger(__name__)


def metadata(*ids):
    return {cid: {"id": cid, "country": "CN", "name": cid.split(".")[0]} for cid in ids}


def parse_rows(rows, meta):
    """Run the actual parser against synthetic (display, tvg-id, tvg-name) rows."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "m3u").mkdir()
        (root / "m3u" / "fixture.m3u").write_text("#EXTM3U\n" + "".join(
            f'#EXTINF:-1 group-title="央视" tvg-id="{tid}" tvg-name="{tvname}"'
            f' tvg-logo="https://example.invalid/CCTV5.png",{name}\nhttps://example.invalid/{i}\n'
            for i, (name, tid, tvname) in enumerate(rows)), encoding="utf-8")
        out = root / "channels.json"
        with (patch.object(parser, "DATA", root), patch.object(parser, "load_config", return_value={}),
              patch.object(parser, "setup_logging", return_value=LOG),
              patch.object(parser, "load_metadata", return_value=(meta, {}, {"CN": {"name": "China"},
                                                                             "US": {"name": "US"}}, {}, {})),
              contextlib.redirect_stdout(io.StringIO())):
            parser.main(["--out", str(out)])
        return {c["raw_name"]: c["id"] for c in json.loads(out.read_text(encoding="utf-8"))}


class PlaylistIdentity(unittest.TestCase):
    def test_numbered_cctv_display_names_and_conflicting_short_ids(self):
        meta = metadata("CCTV1.cn", "CCTV14.cn", "CCTV5.cn", "CCTV4Asia.cn", "CCTV4Europe.cn",
                        "CCTV4America.cn", "CCTV4K.cn", "CCTV8K.cn", "CCTV8.cn", "CCTV5Plus.cn",
                        "CCTV13.cn", "CCTV16.cn", "CCTVPlus1.cn")
        cases = [
            ("CCTV-04", "", "", "CCTV4Asia.cn"),
            ("CCTV-4 中文国际（欧）", "CCTV4Europe.cn@SD", "CCTV4", "CCTV4Europe.cn"),
            ("CCTV-4 中文国际（美） Ⓢ", "CCTV4", "CCTV4", "CCTV4America.cn"),
            ("CCTV4 中文国际", "CCTV4America.cn", "", "CCTV4America.cn"),
            ("CCTV-4K 超高清", "CCTV4", "CCTV4", "CCTV4K.cn"),
            ("CCTV-08K 超高清", "", "CCTV8", "CCTV8K.cn"),
            ("CCTV-05＋ 体育赛事", "CCTV5", "CCTV5", "CCTV5Plus.cn"),
            ("CCTV5+", "", "CCTV5", "CCTV5Plus.cn"),
            ("CCTV5 Plus HEVC", "", "", "CCTV5Plus.cn"),
            ("CCTV-13 新闻", "CCTV1", "CCTV1", "CCTV13.cn"),
            ("CCTV-14 少儿", "", "", "CCTV14.cn"),
            ("CCTV 16 4K HEVC", "", "", "CCTV16.cn"),
            ("CCTV 1 50 FPS", "", "", "CCTV1.cn"),
            ("CCTV+ 1", "CCTVPlus1.cn@SD", "", "CCTVPlus1.cn"),
        ]
        parsed = parse_rows((case[:3] for case in cases), meta)
        for name, _, _, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(parsed.get(name), expected)

    def test_authoritative_satellite_aliases_do_not_depend_on_metadata_order(self):
        meta = metadata("ZhejiangChildrensChannel.cn", "JiangsuBeautyMakeupChannel.cn",
                        "ShandongEducationTV.cn", "ShanxiAgricultureForestrySatelliteTV.cn",
                        "ZhejiangSatelliteTV.cn", "JiangsuSatelliteTV.cn", "ShandongSatelliteTV.cn")
        meta["ZhejiangChildrensChannel.cn"]["alt_names"] = ["浙江卫视"]
        expected = {"浙江卫视": "ZhejiangSatelliteTV.cn", "江苏卫视": "JiangsuSatelliteTV.cn",
                    "山东卫视": "ShandongSatelliteTV.cn", "山西卫视": "ShanxiTV.cn"}
        for ordered in (meta, dict(reversed(meta.items()))):
            aliases = parser.build_zh_alias(ordered)
            self.assertEqual({k: aliases.get(k) for k in expected}, expected)
        self.assertEqual(parse_rows([("浙江卫视4K", "", ""), ("江苏卫视 HEVC", "", "江苏卫视")], meta),
                         {"浙江卫视4K": "ZhejiangSatelliteTV.cn", "江苏卫视 HEVC": "JiangsuSatelliteTV.cn"})

    def test_fuzzy_matching_cannot_merge_different_numbers_or_variants(self):
        for label, other in [("CCTV14少儿", "cctv1"), ("CCTV5+", "cctv5"), ("CCTV4K", "cctv4"),
                             ("CCTV4Europe", "cctv4"), ("CETV12", "cetv1"), ("地方电视12", "地方电视1")]:
            with self.subTest(label=label):
                buckets = parser.build_zh_buckets({other: "wrong.cn"})
                self.assertIsNone(parser.zh_fuzzy_lookup(parser.zh_lookup_keys(label), buckets))

    def test_short_keys_work_even_with_incomplete_metadata(self):
        aliases = parser.build_zh_alias({})
        for name, expected in [("CCTV4", "CCTV4Asia.cn"), ("CCTV4EUO", "CCTV4Europe.cn"),
                               ("CCTV-4 中文国际（美）", "CCTV4America.cn"), ("CCTV4K", "CCTV4K.cn"),
                               ("央视13 新闻", "CCTV13.cn"), ("CCTV5＋ 体育赛事", "CCTV5Plus.cn")]:
            with self.subTest(name=name):
                self.assertEqual(aliases.get(parser.zh_lookup_keys(name)[0]), expected)

    def test_channel_marks_and_quality_tokens_do_not_change_station_number(self):
        rows = [("【高清】CCTV-13 新闻", "", "CCTV1"), ("CCTV-5体育赛事", "", "CCTV5"),
                ("CCTV-4 華語國際（歐洲版）", "CCTV4Asia.cn", ""), ("CCTV4 [4K]", "", ""),
                ("CCTV16 4K", "CCTV4K", ""), ("ＣＣＴＶ５＋ 体育赛事", "", "CCTV5"),
                ("CCTV-5 体育", "", "CCTV5+"), ("CCTV-4K", "", "CCTV4")]
        self.assertEqual(parse_rows(rows, metadata("CCTV1.cn", "CCTV5.cn")), {
            "【高清】CCTV-13 新闻": "CCTV13.cn", "CCTV-5体育赛事": "CCTV5Plus.cn",
            "CCTV-4 華語國際（歐洲版）": "CCTV4Europe.cn", "CCTV4 [4K]": "CCTV4Asia.cn",
            "CCTV16 4K": "CCTV16.cn", "ＣＣＴＶ５＋ 体育赛事": "CCTV5Plus.cn",
            "CCTV-5 体育": "CCTV5.cn", "CCTV-4K": "CCTV4K.cn"})

    def test_satellite_identity_is_not_inherited_by_specialty_channels(self):
        parsed = parse_rows([("湖南卫视快乐垂钓频道", "", ""), ("浙江卫视", "ZhejiangChildrensChannel", ""),
                             ("江苏卫视4K", "", "江苏美妆")], metadata("ZhejiangChildrensChannel.cn"))
        self.assertNotEqual(parsed["湖南卫视快乐垂钓频道"], "HunanTV.cn")
        self.assertEqual(parsed["浙江卫视"], "ZhejiangSatelliteTV.cn")
        self.assertEqual(parsed["江苏卫视4K"], "JiangsuSatelliteTV.cn")

    def test_foreign_canonical_id_is_not_a_chinese_short_id(self):
        rows = [("CCTV-4", "CCTV4.us@SD", ""), ("ABC1", "ABC1.us", "")]
        self.assertEqual(parse_rows(rows, metadata("ABC1.cn")), {"CCTV-4": "CCTV4.us", "ABC1": "ABC1.us"})


class EpgIdentity(unittest.TestCase):
    def match(self, rows, guide, alt=None):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fixture.xml"
            path.write_text("<tv>" + "".join(
                f'<channel id="{key}"><display-name>{name}</display-name></channel>'
                for key, name in guide.items()) + "</tv>", encoding="utf-8")
            sources = [{"name": "51zmt", "path": path, "scope": "country", "country": "CN", "priority": 5}]
            channels = [{"id": cid, "name": name, "raw_id": raw_id, "country_code": "CN"}
                        for cid, name, raw_id in rows]
            with patch.object(epg, "_SOURCES", sources):
                alias, fuzzy = epg.build_index(sources, LOG)
                return epg.match_channels(channels, alias, fuzzy, alt or {}, LOG)

    def test_canonical_station_overrules_conflicting_stream_fields_and_alt_names(self):
        guide = {"1": "CCTV1", "4": "CCTV4", "5": "CCTV5", "6": "CCTV5+", "14": "CCTV13",
                 "15": "CCTV14", "22": "CCTV4EUO", "23": "CCTV4AME", "106": "CCTV4K"}
        rows = [("CCTV4Asia.cn", "CCTV4 中文国际", "15"), ("CCTV14.cn", "CCTV4", "CCTV4"),
                ("CCTV5.cn", "CCTV5+", "CCTV5+"), ("CCTV5Plus.cn", "CCTV-5+ 体育赛事", "5"),
                ("CCTV4K.cn", "CCTV4K 超高清", "CCTV4"), ("CCTV4Europe.cn", "CCTV4", "CCTV4"),
                ("CCTV4America.cn", "CCTV4 美洲", "4"), ("CCTV13.cn", "CCTV-13 新闻", "1")]
        matched = self.match(rows, guide, {"CCTV14.cn": ["CCTV1"]})
        self.assertEqual({k: v["ch_id"] for k, v in matched.items()}, {
            "CCTV4Asia.cn": "4", "CCTV14.cn": "15", "CCTV5.cn": "5", "CCTV5Plus.cn": "6",
            "CCTV4K.cn": "106", "CCTV4Europe.cn": "22", "CCTV4America.cn": "23", "CCTV13.cn": "14"})

    def test_resolved_satellite_ignores_unrelated_raw_ids_in_any_order(self):
        cid = "JiangsuSatelliteTV.cn"
        guide = {"1": "CCTV1", "29": "江苏卫视"}
        rows = [(cid, "江苏卫视", "CCTV1"), (cid, "Jiangsu TV", "")]
        for ordered in (rows[:1], rows, rows[::-1]):
            with self.subTest(rows=ordered):
                self.assertEqual(self.match(ordered, guide)[cid]["ch_id"], "29")
        self.assertEqual(self.match([(cid, "江苏卫视", "江苏美妆")], {"30": "江苏美妆"}), {})

    def test_unavailable_variants_and_local_channels_stay_unmatched(self):
        rows = [("CCTV5Plus.cn", "CCTV5+", "CCTV5"), ("CCTV8K.cn", "CCTV8K", ""),
                ("CCTV4Europe.cn", "CCTV-4 中文国际（欧）", "4"), ("CCTV14.cn", "CCTV14", ""),
                ("Local12.cn", "地方频道12", ""), ("ZhejiangChildrensChannel.cn", "浙江少儿", ""),
                ("JiangsuBeautyMakeupChannel.cn", "江苏美妆", "")]
        self.assertEqual(self.match(rows, {"1": "CCTV1", "4": "CCTV4", "5": "CCTV5", "9": "CCTV8",
                                           "28": "浙江卫视", "29": "江苏卫视", "31": "地方频道1"}), {})

    def test_guide_normalises_chinese_descriptions_without_fixed_numeric_ids(self):
        matched = self.match([("CCTV4Europe.cn", "CCTV-4 Europe", ""), ("CCTV5Plus.cn", "CCTV5+", "")],
                             {"eu": "CCTV4 中文国际（欧洲版）", "sports": "CCTV-5＋ 体育赛事"})
        self.assertEqual({k: v["ch_id"] for k, v in matched.items()},
                         {"CCTV4Europe.cn": "eu", "CCTV5Plus.cn": "sports"})

    def test_duplicate_ids_use_best_evidence_independent_of_input_order(self):
        guide = {"60": "生活频道", "40": "生活频道精选", "30": "生活娱乐", "28": "浙江卫视"}
        rows = [("Local.cn", "生活频道", ""), ("Local.cn", "生活频道精选版", ""),
                ("Other.cn", "生活频道", ""), ("Other.cn", "生活娱乐", ""),
                ("ZhejiangSatelliteTV.cn", "Zhejiang Satellite TV", "")]
        result = self.match(rows, guide)
        self.assertEqual(result, self.match(rows[::-1], guide))
        self.assertEqual(result["Local.cn"], {"src": 0, "ch_id": "60", "priority": 5,
                                             "strength": 2, "source": "51zmt"})
        self.assertEqual(result["Other.cn"]["ch_id"], "30")
        self.assertEqual(result["ZhejiangSatelliteTV.cn"]["ch_id"], "28")

    def test_global_country_suffix_digit_is_not_a_station_number(self):
        src = {"name": "guide", "scope": "global", "priority": 10}
        fuzzy = {"netw": [("network1us2", 0, "Network1.us2"), ("network1ca2", 0, "Network1.ca2")]}
        rows = [{"id": f"Network{n}.us", "name": f"Network {n}", "country_code": "US"} for n in (1, 12)]
        with patch.object(epg, "_SOURCES", [src]):
            matched = epg.match_channels(rows, {}, fuzzy, {}, LOG)
        self.assertEqual({k: v["ch_id"] for k, v in matched.items()}, {"Network1.us": "Network1.us2"})

    def test_ambiguous_provider_id_does_not_duplicate_guide_under_another_station(self):
        guide = {"CCTV5": "CCTV5+ 体育赛事", "CCTV4": "CCTV4 中文国际（欧洲）"}
        rows = [("CCTV5.cn", "CCTV5", ""), ("CCTV5Plus.cn", "CCTV5+", ""),
                ("CCTV4Asia.cn", "CCTV4", ""), ("CCTV4Europe.cn", "CCTV4欧洲", "")]
        self.assertEqual(set(self.match(rows, guide)), {"CCTV5Plus.cn", "CCTV4Europe.cn"})
