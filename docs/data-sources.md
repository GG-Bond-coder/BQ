# 数据来源、授权与数据合同

本文说明当前项目能从哪些来源取数、取到的数据如何变成可复算快照，以及哪些字段还没有达到可交易验收。实现以代码和 `evidence/` 为准，任务书中的供应商能力只作为选型背景。

## 1. 来源状态

| 来源 | 当前用途 | 状态 | 限制 |
|---|---|---|---|
| 合成样本 `tests/fixtures/bars.csv` | 离线演示、手算账本、故障回归 | 已启用 | 两只证券、五个会话；价格和限制价均为测试合同 |
| 授权 CSV | 用户自有或获权导出的日线 | 已启用 | 必须符合第 3 节字段合同；不是任意券商 CSV 的通用导入器 |
| BaoStock 0.9.4 | 沪深 A 股/ETF 日线主源 | 适配器已实现，一日 ETF 连通已验证 | 未完成 20×60 覆盖、连续更新、限制价、公司行动和历史退市池验收 |
| AKShare | 学术研究许可下的小样本抽查 | 未集成 | 只作为候选/对照；端点与字段可能变化 |
| Tushare Pro | 补缺或对照候选 | 未集成 | 需账户权限、积分和用户协议核验 |
| RQData / JQData | PIT、退市池、历史成分等升级候选 | 未集成 | 按需报价与个人用途授权需单独确认 |
| VeighNa / XtData | 已有终端行情与历史回补候选 | 未集成 | 需终端、SDK、账户和行情权限分别验证 |
| 港股/美股/期货数据 | 后续分支 | 未实现 | 不属于首发范围 |

默认配置 `configs/demo.toml` 的 `data.source = "local_csv"`、`data.license = "synthetic_fixture"`，报告和快照清单都会带上这层来源标记。

## 2. 取数、导入与发布是三步

```powershell
# 1) 显式联网取数：只写原始响应和规范化 CSV，不发布
.\.venv\Scripts\python.exe -m personal_quant data fetch-baostock `
  --config configs/demo.toml --kind stock-history `
  --code sh.600000 --start 2026-02-02 --end 2026-02-06 --allow-network

# 2) 显式导入与校验
.\.venv\Scripts\python.exe -m personal_quant data import-csv `
  --config configs/demo.toml --file tests/fixtures/bars.csv
.\.venv\Scripts\python.exe -m personal_quant data validate --config configs/demo.toml

# 3) 通过校验后发布固定快照
.\.venv\Scripts\python.exe -m personal_quant data snapshot --config configs/demo.toml --alias demo
```

约束：

- `data fetch-baostock` 不带 `--allow-network` 会报 `NETWORK_NOT_ENABLED`，不会暗中联网。
- 下载成功不等于数据验收通过；原始 JSON 在 `local/provider_responses/`，规范化 CSV 与其同目录，发布必须单独执行。
- `stock-daily`、`etf-daily` 使用 `--start` 作为查询交易日；`stock-history` 需要 `--code`。
- 发布只读取最近一次成功导入的暂存区；导入失败时旧快照仍可读，但新信号被阻断。

## 3. CSV 字段合同

必需列（缺一列即失败）：

| 字段 | 格式/约束 | 说明 |
|---|---|---|
| `instrument_id` | `XSHG.` 或 `XSHE.` + 6 位数字 | 必须出现在配置 `[instruments]` 中 |
| `trade_date` | `YYYY-MM-DD` | 当地交易日 |
| `bar_start_utc` | 带 `Z` 或 `+00:00` 的 UTC 时间 | 日线示例为 01:30 UTC |
| `bar_end_utc` | 同上 | 必须晚于 start，且不晚于 available_at |
| `available_at` | 同上 | 策略可见时刻；不得早于 bar_end |
| `fetched_at` | 同上 | 抓取时刻 |
| `open/high/low/close` | 正的有限数值 | 必须满足 `low <= min(open, close) <= max(open, close) <= high` |
| `volume` | 非负整数 | 股票用 `share`，ETF 用 `fund_share` |
| `amount` | 非负有限数值 | 当前只接受 `CNY` |
| `tradestatus` | `0` 或 `1` | `0` 表示停牌，成交量必须为 0 |
| `source` | 非空字符串 | 同一证券/交易日只能有一个来源 |
| `revision` | 非负整数（字符串） | `"0"` 合法，`"01"` 不合法 |
| `interval` | 固定 `1d` | 当前只支持日线 |

可选列：`upper_limit`、`lower_limit`、`preclose`、`isST`、`availability_basis`、`volume_unit`、`amount_unit`。

- `upper_limit` / `lower_limit` 必须为正且 `lower <= upper`。缺失时导入只给警告，但回测遇到缺失限制价会以 `MISSING_PRICE_LIMITS` 让委托到期，不猜测涨跌停。
- `volume_unit` 只允许 `share` 或 `fund_share`；`amount_unit` 只允许 `CNY`。其他单位必须在适配器层先转换并保留原始值。
- `bar_start_utc` 与 `bar_end_utc` 换算到北京时间后必须落在 `trade_date` 当天；这能挡住把 UTC 日期直接当交易日的问题。
- 主键为 `instrument_id + interval + bar_start_utc + source + revision`。重复主键失败；同主键不同值按 `CONFLICTING_REVISION` 失败，不静默覆盖。
- 完整校验要求每个配置证券 × 每个 `calendar.sessions` 都有 Bar；缺一个即 `MISSING_BARS`。不允许前值填充或凭空补 Bar。
- 已停牌必须显式给出 `tradestatus=0`；缺行表示未知，不能当成停牌，也不能当成可交易。

最小示例见 `tests/fixtures/bars.csv`。

## 4. BaoStock 映射与单位

| 项目 | 映射 |
|---|---|
| 代码 `sh.600000` | `XSHG.600000` |
| 代码 `sz.000001` | `XSHE.000001` |
| `adjustflag` | 固定要求 `3`（原价）；收到复权响应直接失败 |
| 股票成交量 | `share` |
| ETF 成交量 | `fund_share` |
| 成交额 | `CNY` |
| 日线时间 | `bar_start_utc = 01:30:00Z`，`bar_end_utc = 07:00:00Z`（北京时间 09:30–15:00） |
| 可见时刻 | 推断为下一自然日 02:00 UTC（北京时间 10:00），标记 `availability_inferred` |

已封装的端点：

| CLI `--kind` | BaoStock 端点 | 说明 |
|---|---|---|
| `stock-history` | `query_history_k_data_plus` | 按代码和日期区间取原价日线 |
| `stock-daily` | `query_daily_history_k_AStock` | 指定交易日股票横截面 |
| `etf-daily` | `query_daily_history_k_ETF` | 指定交易日 ETF 横截面 |
| `calendar` | `query_trade_dates` | 交易日历 |

适配器还检查 `query_stock_basic`、`query_all_stock`、`query_adjust_factor` 等端点是否存在，但项目尚未把它们封装成完整的数据集流程。`capabilities()` 明确返回 `pit_financials=False`、`corporate_actions=False`、`price_limits=False`、`coverage_verified=False`。

### 已记录的网络样本

2026-02-05 的 ETF 横截面实际返回 1419 行；`XSHG.510030` 的 `close=1.0870`、`amount=4990416.0000`、`volume=4610000`、`preclose=1.0820`，与任务书样例的精度一致。这只证明该端点、该日期、该证券连通并返回了可解析数据，不证明长期覆盖、发布时点或跨源一致性。原始记录见 `evidence/network_probe.json`。

### 尚未由 BaoStock 提供或验证

- 当日涨跌停价：规范化行中的 `upper_limit` / `lower_limit` 为空，回测会拒绝下单。
- 公司行动：现金分红以外的送股、拆股、配股、ETF 分红/份额拆分未接入；适配器标记为未验证。
- 历史退市池、历史 ST 状态、历史板块规则：未完成。
- 真实发布时刻：目前是推断值，不是供应商 SLA；因此真实数据的首次可执行时点可能偏保守。

## 5. 快照、时点与质量门

1. 原始文件按 SHA-256 存在 `local/catalog/raw/`，重复导入不会重复写。
2. 合并后的行写入 `local/catalog/staging/`，`staging/current.json` 记录文件哈希和内容哈希；重新打开 Parquet 后哈希必须一致。
3. `data validate` 写 `local/catalog/quality/validation.json`；任一次导入失败会在 `last_import.json` 留下失败记录，并使后续发布被阻断。
4. `data snapshot` 只有在完整校验通过后才发布。快照目录以内容指纹命名，别名写入 `local/catalog/aliases/<alias>.json`；旧快照保留供历史复算。
5. 快照清单记录 `snapshot_id`、分区、行数、日期范围、来源、授权类别、质量报告和能力标记。当前能力为 `daily_raw_bars=True`，`pit_financials/historical_universe/corporate_actions=False`。
6. 读取快照时逐个分区核对文件 SHA-256、行数和内容哈希；任何不一致都会失败，不会带病发布。

`MarketDataView.as_of(timestamp)` 只返回在指定时刻已经可见的最新修订。事件回测当前要求每个证券/交易日只有一条 Bar；同一证券同日多条修订会以 `DUPLICATE_BAR` 失败，不能把最新修订混入历史。多修订的时间线消费属于后续能力。

质量门的原则是失败关闭：

- 缺行、重复、单位错误、时间倒置、OHLC 越界、停牌带量、来源冲突都阻止发布。
- 导入失败不删除旧快照，但会阻止新信号；报告会显示数据质量字段。
- 空白查询、部分响应和超时都不能被解释成“没有数据”或“没有订单”。

## 6. 授权与留存

- 配置中的 `[data] license` 和 `authorization` 会进入快照清单和运行清单；不要留空或写不实类别。
- 合成样本与授权 CSV 可以在本机用于研究；对外分享前要按提供方条款脱敏或改用汇总统计。
- BaoStock 的免费节点有访问规则；AKShare/Tushare 等候选源的许可、积分、频率和分钟权限需逐项确认后才能接入。
- 原始响应、规范化 CSV、快照和质量报告分开保存，便于复核；不要把原始响应直接当作已发布数据。

## 7. 20 标的 × 60 交易日覆盖验收清单

任务书第 4.1.2 节要求先完成以下审计，当前尚未执行：

1. 选 20 个标的：沪深普通股票、境内股票型 ETF，并尽量覆盖停牌、风险警示、新上市、退市、除息/拆分案例。
2. 选 60 个交易日，逐标的核对：原价、成交量/额单位、`tradestatus`、交易日、代码映射、缺失行。
3. 记录每个交易日晚间的首次完整到达时间、请求次数、失败类型、重试与补采结果。
4. 对 `symbol/date` 抽样对照官方公告或有权的第二来源；共享上游要注明独立性限制。
5. 检查主键重复为 0、未解释缺口为 0、跨源冲突有记录。
6. 连续观察至少 20 个交易日；达到 `19/20` 完整到达或其他可追踪原因后再更新里程碑。
7. 只有通过上述审计，才把 `coverage_verified`、限制价、公司行动等能力标记为通过。

## 8. 明确未完成

- 20×60 覆盖审计与连续 20 日观察。
- 真实涨跌停、历史板块规则、ST/退市状态和历史证券池。
- ETF 分红/拆分、股票送转/配股、公司行动修订。
- 多修订数据在事件回测中的按可见时点消费。
- AKShare/Tushare/RQData 等候选源的授权接入与跨源对照。
- 真实发布时刻和供应商延迟统计。
