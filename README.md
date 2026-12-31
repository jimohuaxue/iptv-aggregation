# IPTV Aggregation

把世界各地的公开 IPTV 播放列表和 XMLTV 节目单聚合成一份可直接给播放器用的 **M3U + EPG**，
带测速、去重、ffprobe 真实分辨率探测、中文频道专区和按国家/地区拆分。

> Aggregate public IPTV playlists (iptv-org, Free-TV and 16 Chinese lists) + XMLTV EPG
> (epgshare01, 51zmt, fanmingming, 112114, yang-epg, epg.pw), health-check every stream,
> probe real resolutions with ffprobe, and publish M3U playlists + a trimmed EPG over HTTP.

> **▶ 直接用播放器打开：** [**`outputs` 分支**](https://github.com/jimohuaxue/iptv-aggregation/tree/outputs) 里是每天自动更新的成品，
> 推荐 `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_best.m3u`
> （中文台：`.../outputs/iptv_cn.m3u`、`.../outputs/iptv_cn_4k.m3u`；节目单：`.../outputs/epg.xml`）

## 选哪份订阅？

在 [outputs 分支](https://github.com/jimohuaxue/iptv-aggregation/tree/outputs) 的 `stats.json` 确认当前快照已包含 `quality`，再使用下面的新增订阅。本地直接在面板复制链接。旧订阅文件名不变。

| 文件 | 用法 |
|---|---|
| `iptv_cn_best.m3u` | 日常选台。每个中文频道一条，必须测到视频参数，优先解码通过的线路 |
| `iptv_cn_backup.m3u` | 每台最多两条，主线在前，手动切换备用；不是自动故障转移 |
| `iptv_cn_verified.m3u` | 近期 FFmpeg 实际解码通过的中文抽样，可能一个频道多条 |
| `iptv_cn_4k_verified.m3u` | 同时通过探测和解码，二者均不低于 3840×2160 |
| `iptv_best.m3u` | 全球每台一条；未探测的海外源可能仅通过 HTTP 初检 |
| `iptv_stable.m3u` | 当前解码通过，近七个 UTC 日至少三天有样本，成功比例 ≥80%，每台最多一条。冷启动时只有文件头 |

### 检测与排序

- HTTP 只读取响应开头；`working` 与分国家列表剔除已知纯音频，不等同于实播。中文分辨率档不再相信台名，成功参数默认 24 小时过期，失败默认 12 小时再试。
- `quality.limit` 默认每轮选 320 个候选，先 UHD，再按频道轮选央视、卫视、港澳台、地方及其余频道。优先覆盖更多频道，不是全网逐条解码。默认 4 路并发，单路 18 秒超时，解码目标 4 秒，至少 75% 时长、4 帧且相邻媒体时间戳跳跃不超过 1 秒；不保存媒体。只代表本次短样本，不证明长期不卡或原生画质。
- 解码结果复用 12 小时。近期已知解码失败者不参与优选，已验证者优先；同级比较历史成功率 35、首帧速度 20、短样本连续性 20、实测清晰度 15、音轨和码率信息 10。无解码数据时以中性历史/连续性及折减后的 HTTP 延迟估计，未知音轨或码率不加分。
- `data/quality.sqlite3` 按 URL 摘要、UTC 日保留最后一次解码结果或 HTTP 失败；单纯 HTTP 成功不记作播放成功，缺测不补齐。同日反复构建不累加天数。GitHub 只缓存此数据库，缓存被清除会重新积累，和本机结果独立。
- HTTP 部署可在 `config.local.yaml` 设置 `serve.dynamic_epg: true`，按访问地址生成节目单链接，静态下载文件仍使用 `serve.public_url`。GitHub 使用 `IPTV_PUBLIC_URL`。网络变化时需随之更新播放器中的订阅入口。
- `python -m unittest discover -s tests -v` 运行离线测试（需要 FFmpeg）。完整构建后运行 `python scripts/validate.py` 检查节目单、主备、解码、清晰度和独立列表；标准发布工作流验证失败不会覆盖上次快照。

## 特性

- **多源聚合**：iptv-org（全球）+ Free-TV + 16 个中文源（央视 / 卫视 / 地方 / 港澳台），跨来源、跨分辨率合并同一频道
- **节目单**：epgshare01 97 国 + 51zmt + fanmingming + 112114 + yang-epg + epg.pw（CN/JP/RU/TW/HK），
  按优先级匹配、裁剪时间窗、只输出有节目的频道
- **测速**：aiohttp 并发 60，失败项低并发重试一次，结果 12h 内复用
- **分辨率探测**：ffprobe 拿真实宽高（6s 超时 + 15s 重试），中文频道按 4K → 1080p → 720p 排序
- **中文专区**：中文台名 / 短 id 自动映射到规范 id（`CCTV1.cn`、`HunanTV.cn`、`Jade.hk` …），
  输出 720p+ / 1080p+ / 4K 三档
- **按国家拆分**：每个国家/地区单独一个 `countries/<CC>.m3u`
- **开箱即用**：内置 HTTP 服务 + 状态面板，systemd 用户服务 + 每日定时更新
- **成人模块**：单独列表（`iptv_adult*.m3u`）、独立测速，不混进主列表；不想要就把 `adult.enabled` 设为 `false`

## 环境要求

- Python 3.10+（建议 3.12）
- 媒体检查需要 Linux、动态链接的 `ffmpeg` / `ffprobe` 和 `cc`（Debian/Ubuntu `apt install ffmpeg build-essential`，Arch `pacman -S ffmpeg base-devel`）。临时目录需允许加载动态库，路径不含空格或冒号。
- 仅给这两个子进程加载 TCP 目的地址过滤器，拒绝私网、回环、链路本地等地址，包括播放清单子请求；启动时用本机监听器自检，过滤器不可用时不执行媒体请求。不改系统网络，也不能代替隔离不可信解码器的操作系统沙箱。
- 可选：HTTP 代理（部分源站需要）

## 快速开始

```bash
git clone https://github.com/jimohuaxue/iptv-aggregation.git
cd iptv-aggregation

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

./run.sh                            # 抓取 → 解析 → EPG → 测速 → 探测分辨率 → 生成（耗时取决于网络和解码预算）
.venv/bin/python scripts/serve.py   # 前台启动 HTTP 服务，默认 0.0.0.0:8088
```

打开 `http://<你的地址>:8088/` 是状态面板，播放列表地址：

| 文件 | 说明 |
|---|---|
| `iptv.m3u` | 全量（约 2 万条，按国家分组带国旗） |
| `iptv_working.m3u` | 仅测速通过的源（每频道最多 3 条；中文频道保留全部可用源） |
| `iptv_cn.m3u` | 中文频道（含港澳台）多分辨率全收，按 央视频道 / 卫视频道 / 港澳台 / 地方频道 分组 |
| `iptv_cn_hd.m3u` | 中文 720p+（ffprobe 实测分辨率） |
| `iptv_cn_1080p.m3u` | 中文 1080p+ |
| `iptv_cn_4k.m3u` | 中文 4K/8K |
| `countries/<CC>.m3u` | 按国家/地区拆分的可用源（索引 `countries/index.json`） |
| `epg.xml` / `epg.xml.gz` | 合并裁剪后的 XMLTV 节目单 |
| `stats.json` / `report.md` | 统计与中文汇总报告 |

EPG 地址已写进 M3U 的 `url-tvg`，一般不用手动填。

## 在线播放列表（GitHub Actions 自动更新）

仓库的 **`outputs` 分支**由 [`.github/workflows/update.yml`](.github/workflows/update.yml) 每天 05:30（KST）自动重建
（也可以手动在 Actions 页面点 *Run workflow*），直接拿 raw 地址给播放器用：

| 文件 | 地址 |
|---|---|
| 全量 | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv.m3u` |
| HTTP 初检通过 | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_working.m3u` |
| 中文（多分辨率） | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn.m3u` |
| 中文 720p+ | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_hd.m3u` |
| 中文 1080p+ | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_1080p.m3u` |
| 中文 4K | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/iptv_cn_4k.m3u` |
| 节目单 | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/epg.xml`（或 `epg.xml.gz`） |
| 按国家 | `https://raw.githubusercontent.com/jimohuaxue/iptv-aggregation/outputs/countries/CN.m3u`（索引 `countries/index.json`） |
| 统计 / 报告 | `.../outputs/stats.json`、`.../outputs/report.md` |
| 🔞 成人列表 | `.../outputs/iptv_adult.m3u`（全量）、`.../outputs/iptv_adult_working.m3u`（仅可用源） |

- 自动更新的 M3U 里 `url-tvg` 指向 `https://raw.githubusercontent.com/.../outputs/epg.xml`，播放器会自动拉节目单
- 成人列表永远是单独文件，不会混进主列表；不想看就别加这两个文件
- `outputs` 分支每次都是单提交强制覆盖（不累积历史，仓库不会变大）
- 国内访问 raw.githubusercontent.com 不稳定时可以套加速前缀，或自己部署一份（见下文 systemd）
- 工作流通过环境变量 `IPTV_PUBLIC_URL` 覆盖 `serve.public_url`（本地部署不需要设）

## 目录结构

```
iptv-aggregation/
├── config.yaml              # 默认配置（可提交）
├── config.local.yaml        # 个人覆盖（不进 git，可选）
├── run.sh                   # 一键完整流程
├── requirements.txt
├── scripts/
│   ├── common.py            # 配置、下载、名称归一化
│   ├── fetch_sources.py     # 下载 M3U / 元数据 / EPG
│   ├── parse_m3u.py         # 解析 M3U → data/channels.json（中文台名映射）
│   ├── epg.py               # EPG 索引、匹配、裁剪、合并 → output/epg.xml
│   ├── healthcheck.py       # aiohttp 并发测速 → data/health.json
│   ├── probe.py             # ffprobe 分辨率探测 → data/probe.json
│   ├── adult.py             # 成人列表（单独输出，默认开启）
│   ├── build.py             # 总调度：生成 M3U / 精简列表 / countries / stats / report
│   ├── serve.py             # HTTP 服务 + 状态面板
│   └── install_service.sh   # 安装 systemd 用户服务
├── systemd/                 # iptv-serve.service + iptv-aggregator.{service,timer}
├── data/                    # 原始下载与中间结果（gitignore）
├── output/                  # 最终产物（gitignore）
└── logs/                    # aggregator.log（gitignore）
```

## 配置

所有配置在 `config.yaml`；个人部署的 IP / 代理 / 成人源可以放到 **`config.local.yaml`**（已在 `.gitignore`，会深合并覆盖）。

| 配置 | 说明 |
|---|---|
| `proxy` | 下载源站用的 HTTP 代理（也可用环境变量 `IPTV_PROXY`），留空直连 |
| `serve.host` / `serve.port` | HTTP 服务监听地址，默认 `0.0.0.0:8088` |
| `serve.public_url` | 写进 M3U 的 EPG 地址，**播放器要能访问**，部署时改成局域网/公网地址 |
| `playlist.max_streams_per_channel` | 精简列表每频道最多保留几个源（默认 3） |
| `playlist.cn_keep_all` | 中文频道保留全部可用源（默认 `true`） |
| `epg.hours_back` / `epg.hours_ahead` | 节目单时间窗（默认前 6h / 后 48h） |
| `epg.sources.*` | 各 EPG 源开关与优先级（数字越小越优先） |
| `health.concurrency` / `health.max_age_hours` | 测速并发（默认 60）与结果缓存时间 |
| `probe.concurrency` / `probe.timeout` / `probe.retry_timeout` | ffprobe 探测并发与超时 |
| `sources.m3u` / `sources.m3u_cn` | 全球 / 中文 M3U 源列表 |
| `adult.enabled` / `adult.sources` | 成人模块开关（默认开启）与源列表，单独输出 `iptv_adult*.m3u` |

## 定时更新与后台服务

```bash
bash scripts/install_service.sh
```

会安装并启用两个 systemd 用户服务：

- `iptv-serve.service`：常驻，提供 `:8088` 的播放列表 / EPG / 状态面板
- `iptv-aggregator.timer`：每天 05:30 跑一次完整更新（`Persistent=true`，可补跑）

```bash
systemctl --user status iptv-serve.service
systemctl --user list-timers iptv-aggregator.timer
systemctl --user start iptv-aggregator.service   # 手动触发一次
journalctl --user -u iptv-aggregator.service -n 50
```

脚本会按当前项目路径渲染 `systemd/*.service` 里的 `@PROJECT_DIR@`，克隆到任意目录都能用。

## 工作流程

```
fetch_sources.py  下载 M3U / 元数据 / EPG 到 data/
      ↓
parse_m3u.py      解析 + 去重 + 中文台名映射 → data/channels.json
      ↓
epg.py            索引 EPG 频道、匹配、裁剪时间窗 → output/epg.xml(.gz)
      ↓
healthcheck.py    aiohttp 测速（12h 缓存）→ data/health.json
      ↓
probe.py          ffprobe 探测中文可用源真实分辨率 → data/probe.json
      ↓
build.py          写 iptv*.m3u / countries/*.m3u / stats.json / report.md
      ↓
serve.py          0.0.0.0:8088 提供文件 + 状态面板
```

常用参数：

```bash
./run.sh --skip-fetch          # 不下载源文件，仍会执行其他检测
./run.sh --skip-health         # 不测速，不发起新解码
./run.sh --skip-decode         # 仅复用近期解码样本
./run.sh --skip-epg            # 不重建节目单
./run.sh --skip-probe          # 不探测分辨率，不发起新解码
./run.sh --force-fetch         # 强制重新下载所有源
.venv/bin/python scripts/epg.py       # 单独重建 EPG
.venv/bin/python scripts/probe.py     # 单独探测中文分辨率
.venv/bin/python scripts/adult.py     # 单独生成成人列表
```

## 数据来源

| 类型 | 来源 |
|---|---|
| 全球频道 | [iptv-org/iptv](https://github.com/iptv-org/iptv)、[Free-TV/IPTV](https://github.com/Free-TV/IPTV) |
| 中文频道 | fanmingming/live、best-fan/iptv-sources、xiaotian112233/iptv-m3u、Kevin2025-sys/IPTV-Free-24H、gavin-gu-oss/iptv-curated-feed、zbds、vbskycn/iptv、CCSH/IPTV、YanG-1989/m3u、lanhanw/iptv-1080p-4k、lwp312881667/mytv-cloud、Guovin/iptv-api、zbefine/iptv |
| 元数据 | [iptv-org API](https://github.com/iptv-org/api)（channels / countries / categories） |
| 节目单 | [epgshare01](https://epgshare01.online/epgshare01/)、[51zmt](https://epg.51zmt.top:8000/)、[fanmingming](https://live.fanmingming.com/e.xml)、[112114](https://epg.112114.xyz/)、[yang-epg](https://iptv.yang-1989.xyz/epg.xml.gz)、[epg.pw](https://epg.pw/) |

感谢这些公开项目；本项目只做聚合，不拥有任何频道内容。

## EPG 匹配逻辑

1. **精确 id**：`tvg-id` 去掉 `@SD/@HD` 后与 EPG channel id 一致
2. **归一化 id**：小写、去标点、繁转简（`Phoenix.InfoNews.Channel.hk` == `PhoenixInfoNewsChannel.hk`）
3. **频道名 / alt_names**：iptv-org 的 `alt_names`（含中文名、日文名）参与匹配
4. **中文别名**：省市卫视英文名 → `XX卫视`，CCTV / CGTN / TVB / 凤凰 / TVBS / 三立 / 东森 等内置别名
5. **模糊匹配**：同国家范围内做包含 / 相似度 ≥ 0.88 的匹配
6. **国家过滤**：epgshare 只接受国家后缀一致的候选（`.us`、`.us2`、`.uk`…），
   51zmt / fanmingming / 112114 / yang-epg / epg.pw 只匹配对应国家
7. 只保留「列表里存在的频道」+「前 6h ~ 后 48h 的节目」，所以 `epg.xml` 只有几十 MB

## 实测规模（一次运行示例）

- 条目 21,992 / 去重频道 13,366 / 190 个国家地区
- 测速：12,929 / 21,992 可访问（58.8%），9,075 个频道至少有 1 个可用源
- EPG：3,173 个频道 / 195,255 条节目（中文区 517 个频道）
- 中文区（含港澳台）：2,394 个频道，1,356 个可用；720p+ 2,156 条、1080p+ 1,365 条、4K 16 条
- 公开源本身不稳定，数字每天都会变

## 已知限制

- 公开源大量失效 / 地域限制，可用率通常 50%–70%，请优先使用优选或解码验证列表
- 节目单覆盖约 25%：县市级地方台在公开 EPG 里本来就没有
- 4K 源很少且启动慢（部分 4K 流需要 10s 以上才出画面）
- 测速并发不要开太高（>100 时部分家用 NAT 会出现大量连接超时），默认 60 已带失败重试
- 首次运行需要下载约 300 MB、耗时取决于网络、并发和解码抽检预算

## 免责声明

本项目仅聚合网络上公开可访问的直播流链接，不存储、不转播任何视频内容；所有频道与节目版权归原广播机构所有。
如有侵权请联系删除。使用者应自行遵守所在地区的法律法规。成人模块单独输出，可在 `adult.enabled` 关闭。

## License

[MIT](LICENSE)