# 股民舆情指标

## 定位

舆情是 BILLIONAIRE QUANT 的独立参考面板和日报，不进入回测撮合、不改变交易规则，也不代表真实资金流或公司基本面。每个交易日生成：

- 每只证券的舆情分（-1 到 +1）、偏多/偏空/中性帖子数、独立作者数、热度、置信度
- 互动量加权后的整体舆情，以及近 7 次变化
- 当日最具代表性的帖子标题、作者、阅读和评论数
- 独立的 HTML 日报，可离线打开

## 数据源与边界

当前自动源是三个公开列表页：

| 来源 | 页面 | 抓取字段 | 说明 |
| --- | --- | --- | --- |
| 东方财富股吧 | `guba.eastmoney.com/list,<代码>.html` | 标题、作者、阅读、评论、更新时间 | 主源；按板块代码过滤跨板块资讯 |
| 新浪股吧 | `guba.sina.com.cn/?s=bar&name=<sh/sz代码>` | 标题、作者、点击、回复、时间 | 活跃度较低，回溯窗口放宽到 10 天 |
| 淘股吧 | `www.tgb.cn/quotes/<代码>` | 标题、正文摘要、作者、发帖时间 | 服务端渲染首屏，不追登录后深分页 |

- 只抓取公开列表中的标题、作者、阅读/回复数和更新时间；淘股吧额外读取列表自带的正文摘要。
- 详情页需要登录或滑动验证码时不抓取，也不绕过任何验证码、登录或访问控制。
- 页面请求低频、串行，默认每次间隔 1.5 秒，只抓配置中的证券板块。
- 列表可能混入广告、荐股和跨板块资讯，程序按板块代码、标题去重和广告关键词过滤，但不能保证完全干净。
- 单个来源失败会记录在 `errors`，其它来源继续；`source_status` 标记每个来源的 `ok/empty/failed/disabled`。

雪球、同花顺等需要登录或脚本渲染的论坛通过 **CSV/JSON 手工导入**接入，避免依赖登录 Cookie。导入字段：

```csv
instrument_id,published_at,title,content,author,reads,comments,url,source
XSHG.600000,2026-12-07 09:30,公司利好，业绩超预期,,张三,1200,35,https://example.com/post/1,雪球
```

`instrument_id` 和 `title` 必填；`content`、`author`、`reads`、`comments`、`url`、`source` 可选。导入后与自动抓取帖子一起聚合。

## 本地使用

```powershell
cd "D:\量化开发\personal-quant"

# 抓取 + 分析 + 生成日报（显式允许联网）
.\.venv\Scripts\python.exe -m personal_quant sentiment daily `
  --config configs\sentiment.toml --date 2026-12-07 --allow-network

# 只用已有帖子重新分析（离线）
.\.venv\Scripts\python.exe -m personal_quant sentiment analyze `
  --config configs\sentiment.toml --date 2026-12-07

# 生成清洗与深度分析（会重算当日日报与分析报告）
.\.venv\Scripts\python.exe -m personal_quant sentiment insights `
  --config configs\sentiment.toml --date 2026-12-07

# 导入其他论坛导出文件
.\.venv\Scripts\python.exe -m personal_quant sentiment import `
  --config configs\sentiment.toml --file D:\exports\xueqiu.csv --date 2026-12-07

# 查看最新状态
.\.venv\Scripts\python.exe -m personal_quant sentiment status `
  --config configs\sentiment.toml
```

输出位置：

| 路径 | 内容 |
| --- | --- |
| `local/sentiment/raw/<日期>/` | 原始公开列表 HTML，便于复查 |
| `local/sentiment/posts/<日期>.parquet` | 规范化帖子与去重后的归档 |
| `local/sentiment/daily/<日期>.json` | 当日完整聚合结果（含清洗报告与数据质量） |
| `local/sentiment/latest.json` | 最新一次结果，GUI 读取此文件 |
| `local/sentiment/reports/<日期>.html` | HTML 舆情日报 |
| `local/sentiment/insights/<日期>.json` | 清洗与深度分析 JSON |
| `local/sentiment/reports/insights-<日期>.html` | 清洗与深度分析 HTML 报告 |

桌面工作台会在行情头部显示所选证券的舆情徽标，底部 **舆情** 页展示摘要和代表性帖子；右上角 **更多 → 打开舆情日报** 可直接打开最新报告，舆情页的 **分析报告** 按钮打开清洗与深度分析。分析摘要会显示清洗剔除数和数据质量等级。

## 打分口径

- 本地金融词典匹配利好/利空短语，处理否定词、程度词、不确定语气和“不涨反跌”等转折。
- 标题权重高于正文；帖子按 `阅读 + 5 × 评论` 的互动量加权，单帖权重设上限，避免一条热帖支配全场。
- 偏多/偏空阈值是 ±0.18；强偏多/强偏空是 ±0.55。
- 广告、荐股、拉群等关键词直接剔除；同标题帖子只保留一条。
- 置信度按当日有效帖子数：低于配置的 `min_posts` 为低，达到 `confidence_posts` 为高。
- 词典模型对反讽、暗语、跨板块噪音仍会误判，因此舆情只适合作为参考，不应单独触发交易。
- 单帖标题截断到 500 字、正文截断到 2000 字，避免超长文本拖垮聚合。

## 清洗与深度分析

聚合前先做确定性清洗，结果写入日报的 `cleaning` 字段和独立分析报告：

- **文本归一化**：HTML 实体/标签、全角字符、零宽字符、URL、Emoji 和连续空白统一处理；保留原帖标题用于展示，分析使用归一化文本。
- **过滤**：日期不符、非配置证券、空标题、低信息帖（纯股票标签、纯数字、重复字符）、广告/荐股/拉群关键词。
- **去重**：先按证券 + 归一化标题精确去重，再用字符 3-gram Jaccard（默认阈值 0.82）和公告前缀包含规则识别近似重复；同组保留阅读/评论互动量最高的一条。
- **作者集中度**：按证券统计独立作者数、头部作者占比、HHI、有效作者数（1/HHI），并单独标记名称含“资讯/快讯/公告/新闻/财经/观察”等字样的疑似媒体号。
- **数据质量 A–D**：综合有效帖子数、有效作者数、来源数、头部作者占比、资讯号占比和清洗剔除比例打分；无当日帖子的证券记为 D，但不拖累有样本证券的整体等级。

独立报告包含清洗漏斗、全部已归档日期的清洗汇总（原始/有效/剔除/质量/情绪）、质量表、作者表、来源分歧、24 小时发帖分布、正负面词与高频片段、异常提示（作者刷屏、复制转发、提及量突增、情绪突变、单源、时间集中）、近 7 次趋势和重复合并明细。HTML 报告自包含，随 `reports/*.html` 一起发布到云端；JSON 位于 `insights/`，同步时一并下载。

分析只描述数据质量与舆情结构，不据此给出买卖建议，也不进入回测撮合。

## 并发与压力

- 帖子归档使用跨进程文件锁 + 临时文件原子替换；多个抓取/导入进程同时写同一交易日不会丢帖或留下半个 Parquet。
- JSON、日报 HTML、分析 HTML 同样原子写入，GUI 读取时不会看到未完成的文件。
- 回归包含 12 线程并发写、6 个交易日并发写、120 组随机/截断 HTML 模糊解析、3000 帖压力聚合与清洗/分析报告渲染、4 进程并发分析、8 线程并发回测确定性检查。
- 命令 `pytest -q` 会运行全部压力与并发用例；当前基线见 README 的回归数量。

## 云端每天两次

目标：中午和晚上各跑一次，不依赖你的电脑是否开机。

### 方案 A：GitHub Actions + Pages（推荐，无需服务器）

仓库已包含 [.github/workflows/sentiment.yml](../.github/workflows/sentiment.yml)：

- 定时：北京时间 12:20 和 21:20（UTC `20 4 * * *`、`20 13 * * *`）。
- 每次运行抓取、清洗、分析、生成 HTML，并把 `latest.json`、日报、分析报告/JSON 和运行结果发布到 GitHub Pages。
- 同时保留 30 天的 Actions artifact，包含原始 HTML、Parquet 和每日 JSON。
- 使用 Actions cache 在两次运行之间保留 `local/sentiment` 归档，近 7 次趋势可以跨天累积。
- 若抓取结果为空或全部失败，工作流会在发布前失败，不会用空数据覆盖上一份云端日报。

启用步骤（需要你自己的 GitHub 账号；本地 Git 仓库已初始化并提交，但还没有配置远程仓库或云端凭据）：

1. 新建一个 GitHub 仓库；免费 Pages 需要公开仓库，私有仓库 Pages 取决于账号套餐。
2. 添加本机 SSH 公钥（或使用 Personal Access Token），然后在本目录执行 `git remote add origin <repo>` 并 push；`.gitignore` 已排除 `.venv/` 和 `local/`。
3. 仓库 **Settings → Pages → Build and deployment → Source** 选择 **GitHub Actions**；工作流也尝试通过 `configure-pages` 自动启用。
4. 推送会自动触发一次 `sentiment-daily`；也可在 **Actions** 页手动 `Run workflow` 验证。
5. 发布地址形如 `https://<user>.github.io/<repo>/sentiment`，写入 `configs/sentiment.toml` 的 `cloud.base_url`。
6. 本机同步：

```powershell
.\.venv\Scripts\python.exe -m personal_quant sentiment sync `
  --config configs\sentiment.toml `
  --base-url https://<user>.github.io/<repo>/sentiment --allow-network
```

同步会下载 `latest.json` 和当日 HTML 到 `local/sentiment`，GUI 下次刷新即可看到。GitHub 可能在公开仓库长期无活动后暂停 schedule；每月手动 Run workflow 一次，或改用下面的 VPS 方案。GitHub Actions 出口 IP 在境外，东方财富可能限流或返回不同页面；若云端抓取连续失败，优先改用国内云服务器。

### 方案 B：自己的云服务器

把项目放到服务器（例如 `/opt/personal-quant`），安装 Python 3.13、创建 `.venv` 并 `pip install -e .`，然后使用 [deploy/sentiment/crontab.example](../deploy/sentiment/crontab.example) 的两次定时任务。用 [deploy/sentiment/nginx.conf.example](../deploy/sentiment/nginx.conf.example) 暴露 `latest.json` 和日报，再把 `cloud.base_url` 指向该地址，本机执行 `sentiment sync`。

### 为什么现在不能直接替你启用

云端定时任务必须落在你的 GitHub 仓库、云服务器或其它云账号里。当前工作目录没有 Git remote，也没有云平台凭据，因此无法从这里创建并激活云端资源。工作流、VPS crontab、Nginx 示例和同步命令已经准备好；提供仓库/服务器访问方式后即可接通。

## 配置

`configs/sentiment.toml`：

- `universe.instruments`：证券代码列表，板块代码取点号后的六位数字。
- `names`：报告和 GUI 显示名。
- `sources.<name>.enabled`：是否启用东方财富、新浪或淘股吧自动源。
- `sources.<name>.pages`：每个板块最多抓取几页列表；淘股吧只有首屏。
- `lookback_days`：列表回溯天数；东方财富默认 1，新浪/淘股吧默认 10，用于补齐低活跃板块。
- `delay_seconds`、`timeout_seconds`：低频抓取参数。
- `analysis.min_posts`、`confidence_posts`：置信度阈值。
- `analysis.min_title_chars`：标题核心字符少于该值视为低信息帖，默认 4。
- `analysis.near_duplicate_threshold`：近似重复的 3-gram Jaccard 阈值，默认 0.82；调高更保守。
- `analysis.author_alert_share`：头部作者占比告警线，默认 0.4。
- `analysis.spam_keywords`：广告过滤词。
- `cloud.base_url`：云端 Pages/静态站点根地址。

## 限制

- 东方财富和新浪只分析标题；淘股吧带列表正文摘要；没有绕过详情页验证码，深层正文语义仍缺失。
- 论坛页面结构可能变化，解析失败会写入 `errors` 和日报提示，不会伪造数据。
- 首次部署前没有历史舆情；近 7 次趋势会从第一次运行开始积累。
- 舆情不是投资建议，也不能替代数据质量、限制价、流动性和风控检查。
