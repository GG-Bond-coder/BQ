# 市场规则、费用与公司行动

本文说明回测引擎当前实际执行的 A 股/ETF 规则、配置方式和规则版本边界。它描述的是**已实现行为**，不是交易所规则的完整实现；真实交易前仍需按官方规则和券商合同逐项验收。

## 1. 当前支持范围

| 能力 | 状态 | 说明 |
|---|---|---|
| 市场/币种 | 仅 `CN_EQUITY` / `CNY` | `load_config` 拒绝其他市场和币种 |
| 周期 | 仅 `1d` | 不支持分钟、盘口和逐笔 |
| 产品 | 股票、ETF | `product` 必须为 `stock` 或 `etf` |
| 方向 | 普通现金多头 | 不支持融资融券、卖空、期权、期货 |
| 委托 | DAY 限价意图 | 每个意图在下一个可用开盘尝试一次；剩余到期 |
| 成交模型 | 次日开盘代理 | 没有盘口排队推断；跳空、滑点和限制价显式计入或拒绝 |
| 交收 | T+1（股票强制） | ETF 可通过 `settlement_days=0` 配置；没有日内行情，不等于完成日内回转回测 |
| 停牌/限制价 | 显式字段驱动 | 缺失限制价默认失败关闭；`rules.price_limit_mode="infer"` 时按 `preclose`、`limit_pct`（ST 股票 5%）推算，缺 `preclose` 仍失败关闭 |
| 费用 | 配置化 | 佣金、最低佣金、固定费、过户费、卖出印花税；按单/按成交计费 |
| 公司行动 | 仅现金分红 | 送股、拆股、配股、ETF 分红/拆分明确报错 |

## 2. 规则配置

全局默认在 `[rules]`，单个证券可覆盖：

```toml
[rules]
lot_size = 100
tick_size = "0.01"
settlement_days = 1
participation_rate = "0.1"
slippage_bps = "0"
volume_lookback = 20

[instruments."XSHG.600000"]
product = "stock"
lot_size = 100
tick_size = "0.01"
settlement_days = 1
listing_date = "1999-11-10"
# delisting_date = "..."

[instruments."XSHG.510030"]
product = "etf"
lot_size = 100
tick_size = "0.001"
settlement_days = 1
```

覆盖顺序：`[rules]` 基础值 → `[instruments.<id>]` → 当日有效的 `[[rules.versions]]`。只要配置了 `versions` 而当前交易日没有命中版本，就报 `NO_EFFECTIVE_RULE`，不会退回默认值。

日期化规则示例：

```toml
[[rules.versions]]
effective_from = "2026-07-06"
effective_to = "2026-12-31"
lot_size = 100
tick_size = "0.01"
settlement_days = 1
```

`effective_from` / `effective_to` 是交易日字符串；`effective_to` 可省略。命中多个版本时取 `effective_from` 最大者。上市/退市日期在判断前先检查，未上市或已退市报 `NOT_LISTED`。

## 3. 时间线与防前视

引擎把下面几类事件放在同一条时间轴上排序：

| 事件 | 时间 | 行为 |
|---|---|---|
| 开盘 | 交易日 01:30 UTC（北京 09:30） | 结算/释放昨日卖出待结算、处理分红、尝试执行昨日委托 |
| 收盘 | 交易日 07:00 UTC（北京 15:00） | 用当日收盘估值、登记分红资格、生成下一轮目标 |
| 数据发布 | 每条 Bar 的 `available_at` 最大值 | 只有全证券数据齐全才发布；之后才允许生成信号 |

规则：

- 信号只能使用 `available_at <= signal_at` 的 Bar；`data_available_at → signal_at → submit_at → fill_at` 全部写入产物。
- 全证券未齐全时记录 `DATA_GAP: INCOMPLETE_UNIVERSE`，不生成信号；缺失 Bar 不会用前值补。
- 晚到的历史发布如果已被更新交易日覆盖，记录 `SIGNAL_SKIPPED: SUPERSEDED_PUBLICATION`，不回头改早期信号。
- 委托在信号之后、严格晚于信号日的下一个开盘尝试；不会在信号当日开盘成交。
- BaoStock 的可见时刻是推断值（下一自然日 10:00 北京时间），因此真实数据的最早成交可能落在 T+2，而不是 T+1；这是保守处理，接入真实发布时点后可替换。
- 压力情景 `signal_delay_1day` 会把 `available_at` 整体后移 24 小时；`signal_delay_sessions` 则按会话延后发布。

## 4. 委托前校验与成交条件

`InstrumentRules.validate` 在生成委托和开盘执行时都会检查：

| 检查 | 失败结果 |
|---|---|
| 方向只能是 `BUY` / `SELL` | `INVALID_SIDE` |
| 数量为正整数 | `INVALID_QUANTITY` |
| 限价必须落在最小价位上（`price % tick_size == 0`） | `INVALID_TICK` |
| 买入数量必须是整手 | `INVALID_BUY_LOT` |
| 卖出数量不能超过可卖量 | `INSUFFICIENT_SELLABLE_T1` |
| 零股卖出只能清掉全部可卖量 | `ODD_LOT_MUST_CLEAR` |

开盘执行阶段还会依次检查：

1. 证券当日配置有效；未配置或未上市/已退市 → `REJECTED`。
2. 当日 Bar 存在；缺失 → `EXPIRED: MISSING_BAR`。
3. `tradestatus == "1"`；停牌 → `EXPIRED: SUSPENDED`。
4. `upper_limit` / `lower_limit` 都存在；缺失 → `EXPIRED: MISSING_PRICE_LIMITS`。仅当 `rules.price_limit_mode="infer"` 且 Bar 提供 `preclose` 时，才按 `limit_pct` 推算（ST 股票 5%）；推算失败仍失败关闭。
5. 买入开盘价不低于涨停价 → `EXPIRED: UPPER_LIMIT_NO_LIQUIDITY`；卖出开盘价不高于跌停价 → `EXPIRED: LOWER_LIMIT_NO_LIQUIDITY`。
6. 委托限价本身超出当日涨跌停 → `REJECTED: LIMIT_PRICE_OUT_OF_RANGE`。
7. 计算含滑点的执行价；执行价越过委托限价 → `EXPIRED: LIMIT_NOT_MARKETABLE`；执行价越过涨跌停 → `EXPIRED: EXECUTION_OUTSIDE_PRICE_LIMIT`。
8. 容量：只使用 `trade_date < 当日`、`available_at < 当前时刻`、非停牌的历史 Bar，取最近 `volume_lookback` 条，按 `平均成交量 × participation_rate` 向下取整；没有历史容量 → `EXPIRED: NO_PAST_LIQUIDITY`。
9. 买入冻结按剩余委托数量 × 限价 + 费用计算；不足 → `REJECTED: INSUFFICIENT_CASH`。
10. 单次开盘最多成交一次；部分成交的剩余立即到期，`reason=PARTIAL_DAY_EXPIRED`；不会推断排队或继续撮合。

限价生成使用保守舍入：买入向下取整到价位，卖出向上取整到价位。执行价含滑点后按对委托不利的方向舍入：买入向上、卖出向下。两者不是同一个函数，避免把“限价”当作“成交价”。

## 5. 资金、持仓与 T+1

账本使用 `Decimal`，金额保留到分：

- `cash`：现金；`frozen`：买单冻结；`available = cash - frozen`。
- `sale_unsettled`：卖出待结算金额；`withdrawable = max(0, available - sale_unsettled)`。
- 卖出成交后现金增加，但待结算金额也增加；下一个开盘 `settle()` 清零待结算。卖出款可用于当日买入，但不可取，符合“可用/可取”分离。
- 买入成交后生成一个 Lot，`sellable_session = 成交会话 + settlement_days`。股票强制 `settlement_days >= 1`，所以当日买入不可卖；ETF 配置为 0 时可在同一会话卖出，但引擎没有日内行情。
- 卖出按 Lot 先进先出扣减，成本按剩余数量比例保留；可卖量不足直接失败。
- 估值 = 现金 + 应收 + Σ(最新有效收盘价 × 数量)。停牌或缺 Bar 的持仓沿用最近标记，`stale_valuation=true`；陈旧价格只用于估值，不能生成可成交 Bar。
- 每日权益写入 `equity`，持仓明细写入 `positions`，包含 `sellable`、`stale`、`market_value`。

## 6. 费用

费用配置：

```toml
[fees]
fixed = "1"
commission_rate = "0"
minimum = "0"
stamp_tax_rate = "0"
transfer_rate = "0"
charge_unit = "order"   # 或 "fill"

[fees.products.etf]
commission_rate = "0.0003"
minimum = "5"

[[fees.versions]]
effective_from = "2023-08-28"
stamp_tax_rate = "0.0005"
```

计算口径：

- 佣金 = `fixed + max(minimum, 成交额 × commission_rate)`；成交额为 0 时佣金为 0。
- `charge_unit="order"` 时，最低佣金按委托累计成交额计算增量；`charge_unit="fill"` 时每笔成交独立计算。
- 过户费按成交额 × `transfer_rate`，买卖都收。
- 印花税只在卖出时按成交额 × `stamp_tax_rate` 收取。
- 费用版本和产品覆盖先按交易日选版本，再叠加 `fees.products.<product>`；没有命中版本报 `NO_EFFECTIVE_FEE`。
- 当前引擎一次开盘只产生一笔成交，因此“按单”和“按成交”在现有回测里通常等价；测试里用不同配置区分两者，不能把演示的 1 元固定费当成券商收费。

真实接入前必须取得券商合同或交割单，分别核对佣金最低值、规费、过户费、印花税和是否已包含在佣金中，避免重复计费。

## 7. 公司行动

当前只支持现金分红。事件字段：

| 字段 | 约束 |
|---|---|
| `event_id` | 唯一；重复报 `DUPLICATE_CORPORATE_ACTION` |
| `instrument_id` | 必须在配置证券池内 |
| `record_date` / `ex_date` / `pay_date` | 必须满足 `record_date < ex_date <= pay_date`，且都在交易日历内 |
| `cash_per_share` | 非负 |
| `known_at` | 若提供，必须不晚于除权日 01:30 UTC；晚到报 `LATE_CORPORATE_ACTION_UNSUPPORTED` |
| `kind` / `type` | 必须都是 `cash_dividend` |

处理顺序：

1. 登记日收盘：按当时持仓数量登记 `entitled`。
2. 除权日开盘：增加 `receivable = cash_per_share × entitled`，现金不变，权益不变。
3. 付款日开盘：`receivable` 转为 `cash`，权益不变。
4. 默认不扣红利税；税费需作为显式支持的费用或后续事件模型加入，不能静默假设。

送股、拆股、配股、ETF 分红/份额拆分、分拆上市等事件当前直接报 `UNSUPPORTED_CORPORATE_ACTION`，不生成虚构账本。公司的公告修订、重复事件和跨修订版本也尚未消费。

## 8. 规则变更登记

| 日期 | 变更 | 本项目状态 |
|---|---|---|
| 2023-08-28 | 证券交易印花税减半 | 演示未启用；已支持用 `[[fees.versions]]` 按日期配置，真实费率需券商合同确认 |
| 2024-10-08 | 证监会《证券市场程序化交易管理规定（试行）》施行 | 仅实盘准入，不进入回测；见 [实盘准入](live-gateway.md) |
| 2025-07-07 | 沪深程序化交易实施细则施行 | 仅实盘准入；见 [实盘准入](live-gateway.md) |
| 2025-10-09 | 期货程序化交易规定施行 | 不属于首发 A 股/ETF 范围 |
| 2026-07-06 | 沪深 2026 年修订规则生效（任务书提及主板风险警示股票涨跌幅 5%→10%、基金收盘阶段和盘后范围调整） | **未编码**；历史回测必须按生效日拆规则版本，并逐项核对官方原文 |
| 2026-08-28 | 两协会《证券公司交易信息系统接入管理规范（试行）》施行 | 仅实盘准入；见 [实盘准入](live-gateway.md) |
| 2026-12-01 | 大同证券 QMT 内置策略能力调整公告 | 终端可移植性参考，不影响本地回测 |

“未编码”意味着当前引擎不会自动根据日期切换真实交易所规则。若用真实历史数据跑跨规则日期的回测，必须先在配置中补齐日期化 `rules.versions` / `fees.versions`，并用官方公告或获权数据核对，否则结果只能视为研究样本。

## 9. 交易日历与证券池

- `calendar.sessions` 是显式配置的交易日列表，不是交易所日历服务。快照校验要求每证券在每个会话都有 Bar；夜盘、半日市、临时休市、海外夏令时不在当前范围。
- 历史证券池、退市股票、ST 状态、历史板块和上市首日规则尚未接入；配置证券池之外的证券会被拒绝。
- ETF 的 T+0 白名单没有内置；若配置 `settlement_days=0`，只代表账本允许同日卖出，不代表已经验证该 ETF 的真实回转规则。

## 10. 验收映射

| 用例 | 当前证据 |
|---|---|
| 手算五日账本 | `tests/test_engine.py::test_hand_calculated_five_day_ledger`；烟测 `final_equity=10198.00` |
| T+1 与成交去重 | `test_t1_and_fill_deduplication`、`test_explicit_etf_t0_and_stock_t1` |
| 停牌/涨停/跌停零成交 | `test_nontradable_buy_has_zero_fill`、`test_lower_limit_has_zero_sell_fill` |
| 缺 Bar 不成交且不标完整 | `test_missing_bar_is_not_filled_or_complete` |
| 容量只用历史成交量 | `test_open_capacity_uses_past_not_today_volume` |
| 延迟发布不前视 | `test_delayed_publication_cannot_trade_previous_open`、`test_future_price_revision_does_not_change_earlier_signal` |
| 费用按单/按成交 | `test_fees_order_minimum_vs_fill_minimum` |
| 日期化规则/费用 | `test_dated_rules_and_fees` |
| 手数/价位/零股 | `test_lot_tick_and_whole_odd_lot` |
| 现金冻结与不足 | `test_cash_reservation_and_insufficient_funds` |
| 公司行动显式失败 | `test_unsupported_corporate_action_is_explicit` |
| 缺限制价失败关闭 | `test_missing_price_limits_fail_closed` |
| 模拟盘真实费用与不利滑点 | `test_paper_year.py::test_real_fees_and_adverse_slippage`、`test_etf_fee_override_has_no_stamp_tax` |
| 涨跌停推断/涨停无流动性 | `test_paper_year.py::test_price_limit_inference_and_no_liquidity` |
| 模拟盘现金分红生命周期 | `test_paper_year.py::test_cash_dividend_record_ex_pay_lifecycle` |
| 一年期完整账本与周/月报告 | `test_paper_year.py::test_one_year_run_full_ledger_and_weekly_monthly_report` |

## 11. 尚未完成

- 真实涨跌停价、历史板块/ST/上市首日规则、交易所日历和临时调整。
- 送转、拆股、配股、ETF 分红/拆分、红利税和公司行动修订。
- 多修订 Bar 的按可见时点消费。
- 真实券商费用合同、最低佣金、规费和印花税历史版本。
- 盘口/排队、部分成交连续撮合、日内回转、分钟与逐笔。
- 与 VeighNa CTA/PortfolioStrategy 的同口径对照。

## 12. 本地模拟盘（paper）口径

`configs/paper.toml` 是实盘口径模板；`PaperSession` 复用同一套 `InstrumentRules` 与 `FeeSchedule`，并额外提供：

- **成交**：委托在下一交易日开盘按 `open × (1 ± slippage_bps)` 撮合，成交价按对交易者不利方向取整（买入向上、卖出向下），且截断在当日涨跌停内；越过委托限价则不成交并到期。
- **有效期**：委托只尝试一个开盘；剩余数量当日到期，`reserved_cash/reserved_quantity` 释放。
- **费用**：股票佣金最低 5 元、卖出印花税 0.05%、过户费 0.001%；ETF 通过 `[fees.products.etf]` 覆盖为零印花税/过户费。`charge_unit="order"` 时按委托累计成交额计算最低佣金增量。
- **T+1**：买入当日 `sellable=0`；进入下一交易日开盘统一释放。`paper.allow_unsettled_sell=true` 允许收盘后用次日才结算的持仓提交卖单（撮合发生在结算之后）。
- **权益账本**：每日追加 `local/paper/<session>/equity.jsonl`，包含权益、现金、市值、应收、持仓数、累计费用；分析使用完整账本，不受 `state.json` 250 条历史上限影响。
- **现金分红**：登记日收盘登记数量，除权日增加 `receivable`，付款日经 `credit_cash` 入现金；权益在三个阶段保持不变。事件文件通过 `[data] corporate_actions` 显式提供，仅 `cash_dividend`，不支持送转/拆股。
- **周/月分析**：按自然周/自然月输出收益、基准与超额、最大回撤、年化波动、夏普（rf=0）、日胜率、盈亏比、费用、换手、仓位、FIFO 已实现盈亏，并生成 `reports/paper-analysis-latest.html`、按日期归档 HTML 和 `analysis.json`；`paper.auto_report=true` 时每个交易日自动刷新。
- **边界**：日线快照没有盘口排队、分钟/逐笔、日内回转和交易所临时规则；模拟盘结果不能当作实盘成交或实盘收益。
