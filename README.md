# 记录电影（COOF2026）— Tuna 脚本

`coof-movie.py` — 在 Tuna 里输入模糊片名，自动查豆瓣，输出 COOF2026 要填的那套信息。

## 在 Tuna 里怎么用

Tuna 的命令模型是 `subject → action → target`。**片名要放在第一栏（subject），脚本放在第三栏（target）。**

### 方式一（最省事）：复制片名 + 直接回车

1. 复制片名（如 `沙丘 2021`）
2. Tuna 里输入 `记录电影`，直接回车

脚本发现没有输入参数时会读剪贴板；剪贴板是**一行、80 字以内**的文本就当作片名，
否则打印使用说明（不会把你的长文误当片名）。

### 方式二（Tuna 正统用法）：Text Mode + Send to Script

1. 打开 Tuna，**按 `.` 进入 Text Mode**，输入片名
2. **按 Tab 到动作栏，选 `Send to Script`**
3. **按 Tab 到目标栏，选 `记录电影`**，回车

⚠️ **不要**把「记录电影」当第一栏再选 `Run with Input` —— 那个动作的 target 栏是
「挑一个已存在的输入项」（文件、剪贴板条目…）的选择器，不接受现场打的字。
你会看到第三栏只是个选择器，打什么字都进不去。

片名可以这样写：

- `沙丘 2021` — 带年份，用来消歧
- `周处除三害` / `黑客帝国` — 中文名
- `dune` / `matrix` — 英文名
- `https://movie.douban.com/subject/3001114/` 或 `id:3001114` — 直接指定条目

（`Run with Input` 这个动作也有，但它挂在**脚本**这个 subject 上，target 必须是
一个已存在的输入项——比如剪贴板历史里的条目。想现场打字就用方式一或方式二。）

跑完会做三件事：**复制到剪贴板**（直接去 Notion 粘贴）、**弹一条系统通知**、
**在默认浏览器打开豆瓣页面**。不想要浏览器那步就加 `--no-open`。

匹配到多部且分数接近时（比如只输入 `沙丘`，1984 和 2021 并列），不会弹窗，而是列出候选
让你带上年份重跑一次：

```
《倩女幽魂》匹配到多部，带上年份再跑一次就能精确命中：

  倩女幽魂 (1987) · 倩女幽魂    → 输入「倩女幽魂 1987」
  倩女幽魂 (2011) · 倩女幽魂    → 输入「倩女幽魂 2011」
```

高置信度的（如 `黑客帝国`、`dune`）直接命中，不打扰。

> 设计取舍：脚本**默认不弹任何模态对话框**。之前用过 `choose from list` / `display dialog`，
> 但对话框一旦没出现在前台，脚本就会一直卡在那里，表现为「Tuna 里跑完毫无反应」。
> 现在对话框改成需要 `--picker` / `--ask` 显式开启。

## 命令行调试

```sh
~/Library/Scripts/coof-movie.py 沙丘 2021
~/Library/Scripts/coof-movie.py --refresh 沙丘       # 忽略本地缓存重新抓
~/Library/Scripts/coof-movie.py --no-picker 沙丘     # 歧义时直接取最高分，不列候选
~/Library/Scripts/coof-movie.py --picker 沙丘        # 开启弹窗选择（默认关闭）
~/Library/Scripts/coof-movie.py --ask                # 无输入时弹输入框（默认关闭）
~/Library/Scripts/coof-movie.py --no-notion 沙丘     # 只查豆瓣，不写 Notion
~/Library/Scripts/coof-movie.py --no-open 沙丘       # 不打开浏览器
~/Library/Scripts/coof-movie.py --notion-help        # Notion 相关命令
```

排查问题时看 `~/.coof-movie/debug.log`，每次运行都会记录 argv、cwd、PATH 和每一步的结果。
脚本崩溃时会把 traceback 打到 stdout（Tuna 的结果区能直接看到），不再静默失败。

## 数据落在哪

- `~/.coof-movie/config.json` — Notion token + 数据库 id（权限 600）
- `~/.coof-movie/last.json` — 最近一次的完整结构化数据
- `~/.coof-movie/records/<豆瓣id>.json` — 每部一份，本地查询缓存
- `~/.coof-movie/history.jsonl` — 追加式查询历史
- `~/.coof-movie/debug.log` — 运行日志

已查过的片子再查会直接读本地记录，并提示「你之前已经查过了」。

**海报不落盘**：图片是下载到内存后直接转发给 Notion 的，本地不会留下任何图片文件。

## 自动清理

每次运行结束都会顺手清一遍（不需要你做什么，也不占额外时间）：

| 对象 | 规则 |
|---|---|
| `debug.log` | 超过 256 KB 就只保留最后 400 行 |
| `history.jsonl` | 超过 512 KB 就只保留最后 1000 行 |
| `records/*.json` | 超过 180 天没动过的删掉（正式存档在 Notion，本地这份只是缓存） |
| 系统临时目录 | 以 `coof-movie-` 开头的残留 |

想手动看一眼或立即清理：

```sh
~/Library/Scripts/coof-movie.py --stats        # 看当前占用
~/Library/Scripts/coof-movie.py --prune        # 按上面的规则清一遍
~/Library/Scripts/coof-movie.py --prune --all  # 连本地记录一起清空
```

保留天数可以在 `config.json` 里改：

```json
{ "keep_records_days": 30 }
```

> 顺带一提：真按这个用量算，你一年看 300 部片，`records/` 也就 1 MB 出头。
> 清理主要是防日志无限增长，空间本身不是问题。

## 数据来源与限流

豆瓣没有公开 API，这里用的是：

| 用途 | 接口 |
|---|---|
| 搜索（主） | `movie.douban.com/j/subject_suggest` |
| 搜索（备） | `m.douban.com/rexxar/api/v2/search` |
| 详情（主） | `m.douban.com/rexxar/api/v2/movie/<id>` |
| 详情（备） | `movie.douban.com/j/subject_abstract` |

桌面版详情页有反爬（302 到 sec.douban.com），所以详情走移动端接口。

**限流是真实存在的**：短时间内连续请求约十次后，豆瓣会返回空数组或 `need_login`，
通常 1–2 分钟后自动恢复。脚本已经做了自我保护——请求间隔 ≥1.2s、失败等 6 秒重试一次、
命中缓存不重复请求。正常「看完一部记一部」的节奏完全不会触发。

## 已知边界

- 只抓豆瓣自身字段。豆瓣评分与 IMDb 不同源，没有 IMDb 字段。
- 剧集（`is_tv`）也能抓，但默认排序偏向 `type=movie`。
- 走的是非官方接口，豆瓣改版可能失效——失效时脚本会明确报错而不是静默写错数据。

## Notion 自动写入（已配置好）

**不需要 Notion 会员**，API 对免费版开放。

当前用的是你机器上已有的那个 Notion 连接（名字叫 **Tuna**，你在 2026-09-07 授权过）。
token 存在 `~/.coof-movie/config.json`，权限 600。数据库已锁定为
`COOF2026`（`2da09462-a4af-8040-a7dc-fb733cb776c5`）。

> ⚠️ 因为这个 token 属于那个叫 Tuna 的连接，**如果你在 Notion 里删掉那个连接，
> 这里就会失效**。届时新建一个连接、把 COOF2026 页面连给它，然后重跑：
> `coof-movie.py --set-notion-token <新token>`

### 字段映射（按 COOF2026 现有约定）

| Notion 属性 | 类型 | 写入内容 |
|---|---|---|
| `NAME` | title | `中文名 英文名`，如 `沙丘 Dune` |
| `FILM` | rich_text | 固定 `影`（剧集写 `剧`） |
| `YEAR` | rich_text | 上映年份，如 `2021` |
| `time` | rich_text | 片长分钟数，如 `156` |
| `Date` | date | **观看日期** = 跑脚本那天 |
| `NUM` | number | 递增序号，自动取当前最大值 +1 |
| `COUNTRY` | multi_select | 制片国家/地区 |
| `KIND` | multi_select | 类型（剧情/科幻/…） |
| `POSTER` | files | 豆瓣海报——**先下载再上传**到 Notion（见下） |
| `OTHER` | rich_text | **不写**——这是你手写短评的地方，绝不自动覆盖 |

映射是先按属性名认角色、认不出再按同义词猜，换数据库也能用。

### 排查命令

```sh
~/Library/Scripts/coof-movie.py --notion-schema   # 打印属性名 + 类型
~/Library/Scripts/coof-movie.py --notion-dbs      # 集成能看到哪些数据库
~/Library/Scripts/coof-movie.py --set-notion-db <数据库URL或id>
```

## 海报为什么要「下载再上传」

豆瓣图床有**防盗链**：直接把图片链接塞进 Notion 的 files 属性（`external` 类型），
Notion 服务端去抓会被拒，页面里就是一个裂图。你以前手动粘贴能成，是因为浏览器带着
你的会话和 Referer 去取的图。

所以脚本改成三步走：

1. 带 `Referer: https://movie.douban.com/` 把海报下载到本地内存
2. `POST /v1/file_uploads` 创建上传 → multipart 发送图片内容
3. 属性里用 `{"type": "file_upload", ...}` 挂上去

结果属性显示为 `file`（Notion 自己托管）而不是 `external`。代价是海报会占一点
workspace 存储配额，一张几十 KB，可以忽略。

## 已知的网络问题

**2026-12-27 修过一次「Tuna 里一直打转、Notion 没写进去」**：本机 mDNSResponder 解析
`api.notion.com` 冷查询时要卡满 30 秒（`dig` 才几十毫秒），脚本里重试 3 轮 + 海报上传
加起来超过 Tuna 的等待上限，进程被掐掉，只剩豆瓣数据留在本地。

现在的做法：Notion 请求先用 `/usr/bin/dig` 查 `api.notion.com` 的 IPv4（结果缓存到
`~/.coof-movie/dns-cache.json`，5 分钟有效），通过 `socket.getaddrinfo` 补丁固定到这些 IP
直连；直连失败再退回系统代理。整个写入套 45 秒硬超时，超时就放弃 Notion、把结果还回
Tuna，不会再无限转圈。日志里每次会多一行 `解析 api.notion.com → …`。

`api.notion.com` 偶尔会 TLS 断连（`EOF occurred in violation of protocol`），
所以 Notion 请求都带了最多 3 次重试。日志里看到「请求失败（第 1 次）」是正常的，
后面会自动重试成功。

## 去重

写入前会按豆瓣链接查一遍 COOF2026（先按片名 `contains` 缩小范围，再比对 `NAME` 的 href）：
已有同一条就跳过新建，直接返回已有页面链接。所以同一部片重跑（含 `--refresh`）不会多出一条。
