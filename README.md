# 自动生成的播放列表（outputs 分支）

由 [`.github/workflows/update.yml`](https://github.com/jimohuaxue/iptv-aggregation/blob/main/.github/workflows/update.yml) 每天 05:30 (KST) 自动重建，
每次单提交强制覆盖，不累积历史。

| 文件 | 说明 |
|---|---|
| `iptv_cn_best.m3u` / `iptv_best.m3u` | 中文优选 / 全球优选，每台一条 |
| `iptv_cn_backup.m3u` | 中文主备，每台最多两条 |
| `iptv_cn_verified.m3u` / `iptv_cn_4k_verified.m3u` | 抽检实际解码通过 / 其中的实测 4K |
| `iptv_stable.m3u` | 多日解码稳定，积累样本前为空 |
| `iptv_working.m3u` | HTTP 初检通过，不保证解码 |
| `iptv.m3u` | 全量（按国家分组） |
| `iptv_cn.m3u` | 中文频道（含港澳台）多分辨率 |
| `iptv_cn_hd.m3u` | 中文 720p+ |
| `iptv_cn_1080p.m3u` | 中文 1080p+ |
| `iptv_cn_4k.m3u` | 中文 4K/8K |
| `countries/<CC>.m3u` | 按国家/地区拆分（索引 `countries/index.json`） |
| `epg.xml` / `epg.xml.gz` | XMLTV 节目单 |
| `iptv_adult.m3u` / `iptv_adult_working.m3u` | 🔞 成人列表（单独文件，不混进主列表） |
| `stats.json` / `report.md` | 统计与报告 |

raw 地址（把 `<路径>` 换成上表文件）：

```
https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/<路径>
```

例：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_working.m3u`
