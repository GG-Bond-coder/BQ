# BILLIONAIRE QUANT · 本地日线研究平台

## 图形化桌面入口（推荐）

在本目录双击 **`启动量化平台.vbs`**，打开 Binance 风格深色交易终端式的原生桌面工作台。

1. 点击工具栏 **载入演示**，自动生成并展示五日手算回测。
2. 左侧选择策略和资金参数，点击 **运行回测**。
3. 中间切换净值 / 行情，下方查看委托、成交、持仓、资金、**分析** 与 **模拟盘**。
4. 右侧双击历史运行记录；右上角 **打开报告** 查看完整 HTML。

详见 [GUI 使用说明](docs/GUI使用说明.md)。图形界面使用已有 VeighNa 的 Qt，计算使用项目独立 `.venv`；没有更改原 VeighNa 安装。启动失败时用 `启动量化平台.cmd` 查看诊断。

## 股民舆情日报

东方财富、新浪股吧和淘股吧的公开列表页每天可抓取，生成每只证券的舆情分、看多/看空比例、热度、置信度、来源计数和帖子摘要；雪球、同花顺等需要登录或脚本渲染的论坛可通过 CSV/JSON 导入。聚合前会做文本归一化、低信息/广告过滤、精确与近似去重、作者集中度和 A–D 数据质量分级，并输出独立的清洗与深度分析报告。抓取并发安全、单源失败不阻断其它来源，舆情只作为参考面板和 HTML 日报，不进入回测撮合。

```powershell
.\.venv\Scripts\python.exe -m personal_quant sentiment daily `
  --config configs\sentiment.toml --date 2026-12-07 --allow-network

# 仅重算清洗与深度分析
.\.venv\Scripts\python.exe -m personal_quant sentiment insights `
  --config configs\sentiment.toml --date 2026-12-07
```

桌面工作台右上角 **更多 → 打开舆情日报** 查看最新报告，舆情页 **分析报告** 查看清洗漏斗、作者集中度、来源分歧和异常提示。云端每天 12:20 / 21:20 两次运行的工作流和同步方法见 [舆情指标说明](docs/sentiment.md)。

## 回测指标与自动分析

每份运行记录在 `summary.json`、HTML 报告和 GUI **分析** 页输出收益、年化、基准、超额、Alpha/Beta、夏普、索提诺、卡玛、波动率、最大回撤及峰谷/修复、VaR/CVaR、胜率、盈亏比、月度收益、换手、仓位、费用和成交率。基准为配置证券的等权买入持有近似；样本少于 20 个会话时年化类指标留空，自动分析会明确提示样本限制。报告同时叠加策略与基准曲线。

## 本地模拟盘

GUI 底部 **模拟盘** 页或 CLI 使用同一份快照下单，账本持久化到 `local/paper/<session>/ledger.db`，支持幂等提交、冻结资金/持仓、T+1 可卖、次日开盘撮合、上一日成交量容量、涨跌停/停牌/限价检查、对交易者不利的滑点取整、股票/ETF 分产品费用、现金分红和逐日估值。完整权益账本追加写入 `local/paper/<session>/equity.jsonl`，不受状态文件 250 条历史的上限影响；每个交易日自动生成周/月分析 HTML 与 JSON。

```powershell
# 实盘口径模板：真实佣金/印花税/过户费、涨跌停推断、滑点与参与率
.\.venv\Scripts\python.exe -m personal_quant paper status --config configs\paper.toml --snapshot <快照别名> --session year1
.\.venv\Scripts\python.exe -m personal_quant paper submit --config configs\paper.toml --snapshot <快照别名> --session year1 --side BUY --instrument XSHG.600000 --quantity 100 --limit-price 10.50
.\.venv\Scripts\python.exe -m personal_quant paper advance --config configs\paper.toml --snapshot <快照别名> --session year1
.\.venv\Scripts\python.exe -m personal_quant paper report --config configs\paper.toml --snapshot <快照别名> --session year1
```

周/月分析按自然周、自然月统计收益、基准与超额、最大回撤、年化波动、夏普（无风险利率 0）、日胜率、盈亏比、费用、换手、仓位和 FIFO 已实现盈亏；输出 `local/paper/<session>/reports/paper-analysis-latest.html`、按日期归档的 HTML 和 `analysis.json`。运行一年前先用 `data import-csv`（或 `data fetch-baostock`）导入年度数据并建立快照；默认 `demo` 只有 5 个交易日。涨跌停推断仅在 `rules.price_limit_mode="infer"` 时启用，且缺少 `preclose` 时失败关闭；现金分红通过 `[data] corporate_actions` 显式事件文件驱动，不支持送转/拆股。

模拟盘不连接券商、不访问网络，也不代表实盘可成交。它与真实券商的差别、费用和公司行动口径见 [市场规则与费用](docs/market-rules.md)。

依据上级目录《VeighNa 个人量化平台 Codex 开发任务书》实现的首个可运行增量。新项目与已有 `D:\veighna_studio` 分开；默认 `replay`，不加载真实下单通道。

当前状态：P0–P2 主线可运行，P4 有离线 Broker 契约和故障回归雏形；P3 的因子/滚动样本外、P5/P6 的华宝准入和实盘灰度尚未完成。完整边界见 [milestones](docs/milestones.md)，逐项验收见 [acceptance](docs/acceptance.md)。

## 文档索引

| 文档 | 用途 |
|---|---|
| [环境与版本锁](docs/environment.md) | 两个解释器、已核对版本、重建、网络与凭据策略 |
| [数据来源与合同](docs/data-sources.md) | 来源状态、CSV 字段、BaoStock 映射、快照/PIT、20×60 清单 |
| [市场规则与费用](docs/market-rules.md) | T+1、停牌、限制价、费用、公司行动、规则变更登记 |
| [实盘准入与对账](docs/live-gateway.md) | replay/paper/实盘隔离、华宝分支、账单导入与灰度检查 |
| [验收矩阵](docs/acceptance.md) | 任务书 10.2 节逐项对应、手算基准、证据索引 |
| [运维与恢复](docs/operations.md) | 日常顺序、告警阈值、备份恢复、故障处理 |
| [GUI 使用说明](docs/GUI使用说明.md) | 桌面工作台操作 |
| [股民舆情指标](docs/sentiment.md) | 东财/新浪/淘股吧抓取、词典打分、清洗与质量分析、并发存储、日报、导入与云端定时任务 |
| [报告说明](docs/report-surface.md) | 报告内容、统计口径与未实现项 |

## 快速开始（PowerShell）

```powershell
cd D:\量化开发\personal-quant
.\.venv\Scripts\python.exe -m personal_quant doctor
.\.venv\Scripts\python.exe -m personal_quant data import-csv --config configs/demo.toml --file tests/fixtures/bars.csv
.\.venv\Scripts\python.exe -m personal_quant data validate --config configs/demo.toml
.\.venv\Scripts\python.exe -m personal_quant data snapshot --config configs/demo.toml
.\.venv\Scripts\python.exe -m personal_quant backtest run --config configs/demo.toml --strategy hand_calculated --snapshot demo --stress
.\.venv\Scripts\python.exe -m personal_quant replay run --config configs/demo.toml --snapshot demo
.\.venv\Scripts\python.exe scripts/smoke.py
.\.venv\Scripts\python.exe -m pytest -q
```

命令会打印 `report` 的本机路径。用浏览器打开 `local/runs/<run_id>/report.html`；同目录保留运行清单、统计和订单、成交、持仓、权益、信号、事件 Parquet。`scripts/smoke.py` 覆盖导入、校验、快照、手算/等权/买入持有、`replay` 和本地对账，并写 `evidence/smoke.json`；它不执行 `doctor`、联网取数或 VeighNa 投影。当前回归为 `123 passed`，烟测输出 `OFFLINE_SMOKE_PASS ... final_equity=10198.00`。

## 重建独立环境

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-build-isolation -e .
.\.venv\Scripts\python.exe -m pip check
```

锁文件为本机 Windows x64 / Python 3.13 实测版本。运行阶段离线；重装时需预备锁定版本的 wheels 或启用下载。现有 VeighNa 的依赖问题只记录，不在原安装中修复。

## 已实现

- CSV 严格校验、幂等导入、原始文件留存、失败阻断新快照、Parquet 分区和 DuckDB 查询、内容哈希、固定快照、PIT 数据视图。
- BaoStock 原价股票历史、股票/ETF 日批量、交易日历适配；有界重试、schema 检查、能力标记、单进程超时。默认不联网。
- 独立日频事件回放：数据可用之后生成信号、下一交易会话开盘参考、限价/手数、T+1、停牌、缺行情、限制价、历史可见容量和费用版本。
- Decimal 会计、现金与冻结/应收分账、现金分红登记/除息/付款、持有/等权/手算基准、三种压力情景和 HTML 证据报告。
- SQLite 模拟 Broker 雏形：幂等提交、成交去重、冻结、撤单/迟到成交、UNKNOWN、停单、重启、单写者锁、备份与只读对账。
- 已装 VeighNa 的只读导入检查和隔离 SQLite 投影往返验证。

完整验收边界和后续任务见 [milestones](docs/milestones.md)。这不是 P0–P6 全部完成的声明。

## 数据与配置

`tests/fixtures/bars.csv` 是两只证券、五个会话的合成数据，不是真实行情。限制价、费用和交易日均是测试合同。`configs/demo.toml` 中显式列出产品、交易单位、tick 和交收天数。示例固定费用 1 元不代表券商收费。

`data snapshot` 只发布完整且最新一次导入成功的内容。失败时保留已有固定快照供历史复算，不将旧快照伪装成当天已更新数据。`MarketDataView.as_of` 单独支持按可见时刻选修订；事件回测目前要求每证券/日仅一条原价 Bar，含多修订输入会明确报错，不能把最新修订简单混入历史。

网络最小测试：

```powershell
.\.venv\Scripts\python.exe -m personal_quant doctor --network --output evidence/network_probe.json
.\.venv\Scripts\python.exe -m personal_quant data fetch-baostock --kind stock-history --code sh.600000 --start 2026-02-02 --end 2026-02-06 --allow-network
```

取数只写 `local/provider_responses/` 的原始 JSON 与规范 CSV，不自动发布。将样本范围、证券主档和会话写入独立 TOML 后，先核验原价、数量单位、停牌、限制价及公司行动，再导入发布。真实源的限制价和公司行动尚未完成覆盖验收；能力缺项不会标为通过。

## VeighNa 投影

```powershell
.\.venv\Scripts\python.exe -m personal_quant doctor --veighna-python D:\veighna_studio\python.exe --output evidence/environment.json
.\.venv\Scripts\python.exe -m personal_quant data export-vnpy --snapshot demo --veighna-python D:\veighna_studio\python.exe
```

输出到 `local/projections/<snapshot_id>/.vntrader/research_projection.db`，不写原数据库。原版 GUI 加载和 CTA 对照仍需单独验收。桥接层按本机 `vnpy_sqlite 1.1.3` 的数据库时区转换查询边界，并对每条时间、收盘和量往返核对。

## 对账与运行恢复

```powershell
.\.venv\Scripts\python.exe -m personal_quant reconcile run --session 2026-01-09
```

上例读取 smoke 生成的本地模拟账本对照。真实外部对账可传 `--expected 文件 --actual 文件`；二者需是完整规范快照。差异返回非零退出码，不覆盖外部记录。华宝实际账单格式尚未接入。

见 [执行层合同](src/personal_quant/execution/README.md)、[实盘准入与对账](docs/live-gateway.md) 和 [运维说明](docs/operations.md)。

## 继续开发提示词

```text
阅读上级任务书、docs/milestones.md 和 evidence/VERIFICATION.txt。
先运行 pytest 与 scripts/smoke.py，不改动现有 VeighNa 安装和真实账户。
下一迭代优先完成 BaoStock 20 标的×60 交易日覆盖审计、限制价/公司行动证据、
按可用时点消费多修订数据，以及原版 CTA 同口径对照。
每项新增能力补确定性与故障测试；仅更新有证据通过的里程碑状态。
```
