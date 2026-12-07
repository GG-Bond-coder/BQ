# 股民舆情指标

## 定位

舆情是 BILLIONAIRE QUANT 的独立参考面板和日报，不进入回测撮合、不改变交易规则，也不代表真实资金流或公司基本面。每个交易日生成：

- 每只证券的舆情分（-1 到 +1）、偏多/偏空/中性帖子数、独立作者数、热度、置信度
- 互动量加权后的整体舆情，以及近 7 次变化
- 当日最具代表性的帖子标题、作者、阅读和评论数
- 独立的 HTML 日报，可离线打开

## 数据源与边界

当前自动源是**东方财富股吧公开列表页**：

- 只抓取公开列表中的标题、作者、阅读数、评论数和最后更新时间。
- 详情页需要登录或滑动验证码时不抓取，也不绕过任何验证码、登录或访问控制。
- 页面请求低频、串行，默认每次间隔 1.5 秒，只抓配置中的证券板块。
- 股吧列表可能混入跨板块资讯和广告帖，程序按板块代码、标题去重和广告关键词过滤，但不能保证完全干净。

雪球、淘股吧、同花顺等论坛先通过 **CSV/JSON 手工导入**接入，避免依赖登录 Cookie。导入字段：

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
| `local/sentiment/daily/<日期>.json` | 当日完整聚合结果 |
| `local/sentiment/latest.json` | 最新一次结果，GUI 读取此文件 |
| `local/sentiment/reports/<日期>.html` | HTML 舆情日报 |

桌面工作台会在行情头部显示所选证券的舆情徽标，底部 **舆情** 页展示摘要和代表性帖子；右上角 **更多 → 打开舆情日报** 可直接打开最新报告。

## 打分口径

- 本地金融词典匹配利好/利空短语，处理否定词、程度词、不确定语气和“不涨反跌”等转折。
- 标题权重高于正文；帖子按 `阅读 + 5 × 评论` 的互动量加权，单帖权重设上限，避免一条热帖支配全场。
- 偏多/偏空阈值是 ±0.18；强偏多/强偏空是 ±0.55。
- 广告、荐股、拉群等关键词直接剔除；同标题帖子只保留一条。
- 置信度按当日有效帖子数：低于配置的 `min_posts` 为低，达到 `confidence_posts` 为高。
- 词典模型对反讽、暗语、跨板块噪音仍会误判，因此舆情只适合作为参考，不应单独触发交易。

## 云端每天两次

目标：中午和晚上各跑一次，不依赖你的电脑是否开机。

### 方案 A：GitHub Actions + Pages（推荐，无需服务器）

仓库已包含 [.github/workflows/sentiment.yml](../.github/workflows/sentiment.yml)：

- 定时：北京时间 12:20 和 21:20（UTC `20 4 * * *`、`20 13 * * *`）。
- 每次运行抓取、分析、生成 HTML，并把 `latest.json`、日报和运行结果发布到 GitHub Pages。
- 同时保留 30 天的 Actions artifact，包含原始 HTML、Parquet 和每日 JSON。
- 使用 Actions cache 在两次运行之间保留 `local/sentiment` 归档，近 7 次趋势可以跨天累积。
- 若抓取结果为空或全部失败，工作流会在发布前失败，不会用空数据覆盖上一份云端日报。

启用步骤（需要你自己的 GitHub 账号，当前工作目录不是 Git 仓库，也没有云端凭据）：

1. 新建一个 GitHub 仓库；免费 Pages 需要公开仓库，私有仓库 Pages 取决于账号套餐。
2. 在本目录执行 `git init`、提交并 push 到该仓库；`.gitignore` 已排除 `.venv/` 和 `local/`。
3. 仓库 **Settings → Pages → Build and deployment → Source** 选择 **GitHub Actions**。
4. 在 **Actions** 页启用 `sentiment-daily`；可手动 `Run workflow` 验证一次。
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
- `sources.eastmoney_guba.pages`：每个板块最多抓取几页列表。
- `lookback_days`：列表回溯天数；默认 1，用于补抓前一晚的帖子。
- `delay_seconds`、`timeout_seconds`：低频抓取参数。
- `analysis.min_posts`、`confidence_posts`：置信度阈值。
- `analysis.spam_keywords`：广告过滤词。
- `cloud.base_url`：云端 Pages/静态站点根地址。

## 限制

- 只分析标题；没有绕过详情页验证码，因此正文语义缺失。
- 论坛页面结构可能变化，解析失败会写入 `errors` 和日报提示，不会伪造数据。
- 首次部署前没有历史舆情；近 7 次趋势会从第一次运行开始积累。
- 舆情不是投资建议，也不能替代数据质量、限制价、流动性和风控检查。
