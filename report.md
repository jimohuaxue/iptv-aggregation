# IPTV 聚合报告

- 生成时间：2027-01-02T01:55:51+00:00
- 频道条目：21189（去重后 13062 个频道，188 个国家/地区）
- 节目单：2881 个频道有 EPG（覆盖率 22.1%），182316 条节目，epg.xml 65.1 MB（gz 7.1 MB）
- 测速：12349/21189 个源可访问（58.3%），8615 个频道至少有 1 个可用源
- 中文频道（含港澳台）：2343 个频道 / 8889 条；可用 1231 个频道 / 4093 条；720p+ 2675 条，1080p+ 1708 条，4K/8K 12 条
  - 分辨率分布（可用源）：1080p 1695 条、720p 948 条、未知 830 条、576p 402 条、360p 32 条、540p 32 条、480p 26 条、240p 21 条、600p 14 条、4K 12 条、404p 11 条、24p 10 条、768p 8 条、270p 6 条、432p 4 条、852p 4 条、960p 3 条、544p 3 条、816p 3 条、500p 3 条、464p 3 条、670p 2 条、1072p 2 条、714p 2 条、396p 1 条、546p 1 条、804p 1 条、1280p 1 条、400p 1 条、1513p 1 条、528p 1 条、416p 1 条、828p 1 条、606p 1 条、688p 1 条、696p 1 条、622p 1 条、384p 1 条、476p 1 条、824p 1 条、640p 1 条
  - 分组：地方频道 1078/2123 个频道可用；卫视频道 45/53 个频道可用；央视频道 33/37 个频道可用；港澳台 78/141 个频道可用
- 视频抽检：291/320 条解码通过；最近七天最多有 2 天观测。
- 精选订阅：`iptv_best.m3u` 8435 条、`iptv_cn_best.m3u` 1051 条、`iptv_cn_backup.m3u` 1468 条、`iptv_cn_verified.m3u` 291 条、`iptv_cn_4k_verified.m3u` 8 条、`iptv_stable.m3u` 0 条
- 成人频道（单独列表）：160 条 / 124 个频道，137/160 个源可访问，102 个频道可用

## 频道最多的国家/地区

| 国家/地区 | 条目 | 频道 | 有EPG | 可用频道 |
|---|---:|---:|---:|---:|
| China | 8331 | 2206 | 366 | 1153 |
| United States | 2071 | 1685 | 251 | 1038 |
| India | 854 | 791 | 536 | 718 |
| Italy | 631 | 569 | 96 | 366 |
| Russia | 504 | 428 | 85 | 270 |
| Germany | 419 | 374 | 82 | 153 |
| Spain | 316 | 277 | 71 | 219 |
| Dominican Republic | 243 | 238 | 0 | 214 |
| United Kingdom | 324 | 235 | 82 | 178 |
| Romania | 224 | 213 | 112 | 199 |
| Chile | 217 | 206 | 2 | 168 |
| France | 259 | 203 | 105 | 164 |
| Argentina | 199 | 186 | 2 | 134 |
| Mexico | 188 | 182 | 4 | 108 |
| Brazil | 184 | 179 | 37 | 143 |
| Peru | 184 | 179 | 14 | 139 |
| Hungary | 203 | 175 | 73 | 128 |
| Turkiye | 174 | 171 | 66 | 160 |
| Netherlands | 167 | 157 | 27 | 121 |
| Sweden | 274 | 156 | 3 | 7 |

## 使用方式

- 中文优选：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_best.m3u`，解码实测：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_verified.m3u`
- 全量播放列表：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv.m3u`
- 可用源精简列表：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_working.m3u`
- 中文频道（多分辨率，含港澳台）：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn.m3u`
- 中文 720p+：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_hd.m3u`
- 中文 1080p+：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_1080p.m3u`
- 中文 4K/8K：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_4k.m3u`
- 按国家/地区拆分：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/countries/<CC>.m3u`（索引 `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/countries/index.json`）
- 节目单：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/epg.xml`
- 成人/情色列表（单独）：`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_adult.m3u`（全量）、`https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_adult_working.m3u`（仅可用源）
