# 验收矩阵与证据索引

本文把任务书第 10.2 节的验收到当前代码、测试和证据文件逐项对应。状态只按已有证据填写；“部分”表示合成样本或离线合同通过，但真实数据/账户条件尚未验收。

## 1. 当前回归

| 项目 | 最近结果 | 证据 |
|---|---|---|
| 全部测试 | `123 passed` | 本次 `pytest -q`；`evidence/gui/VERIFICATION.txt` 记录 GUI 与回归证据 |
| 离线烟测 | `OFFLINE_SMOKE_PASS rows=10 final_equity=10198.00 reproducible=true reconcile=true` | `evidence/smoke.json` |
| 环境盘点 | 研究环境 3.13.8 / 64 位；VeighNa 4.4.0 导入全部 ok | `evidence/environment.json` |
| BaoStock 一日 ETF | 1419 行；`510030` 2026-02-05 `close=1.0870`、`amount=4990416.0000` | `evidence/network_probe.json` |
| GUI 自检 | `controls=8 tables=6`；Qt 6.8.2.1；启动检查 `ok=true`；组件测试 13 项 | `evidence/gui/VERIFICATION.txt`、`local/gui/component-test-results.json` |
| 桌面点击确认 | 待真实可见窗口确认 | 组件级 QProcess 测试已通过 |

测试构成：

| 文件 | 数量 | 覆盖 |
|---|---:|---|
| `tests/test_data.py` | 28 | 字段校验、幂等导入、快照、PIT、损坏检测、BaoStock 适配器 |
| `tests/test_engine.py` | 26 | 手算账本、T+1、停牌/限制价、容量、费用、日期化规则、公司行动 |
| `tests/test_execution.py` | 16 | 离线 Broker、幂等、撤单竞态、UNKNOWN、单写者、备份、对账 |
| `tests/test_gui_bridge.py` | 14 | GUI 子进程边界、参数覆盖、路径/哈希校验、联网门禁、模拟盘动作 |
| `tests/test_integration.py` | 5 | 全链路、默认离线、小样本指标、限价有效性、报告来源标记 |
| `tests/test_sentiment.py` | 9 | 三源解析、抓取隔离、词典、聚合、并发存储、云端同步 |
| `tests/test_paper.py` | 4 | 模拟盘买入、T+1、卖出、撤单、非法参数、快照隔离 |
| `tests/test_paper_year.py` | 7 | 真实费用、不利滑点、涨跌停推断、现金分红、分红崩溃幂等、成交量共享、一年期完整账本与周/月报告 |
| `tests/test_stress.py` | 8 | 并发写、跨进程分析、模糊 HTML、3000 帖压力、指标边界、长样本完整指标、并发回测 |

## 2. 任务书第 10.2 节逐项对应

| 用例 | 当前覆盖 | 状态 | 仍缺 |
|---|---|---|---|
| 源与日期边界 | `test_csv_snapshot_idempotent_roundtrip`、`test_incremental_import_and_missing_rows`、`test_provider_no_truncated_last_row_and_unadjusted_mapping` | 部分 | 真实源分页最后一条、20×60、连续 20 日观察 |
| 时间相容 | `test_validation_rejects_bad_rows` 的 UTC/时区用例、`test_delayed_publication_cannot_trade_previous_open` | 部分 | 期货夜盘、海外 DST；当前仅 CNY 日线 |
| 多标的缺数据 | `test_suspension_is_explicit_but_missing_bar_not_filled`、`test_missing_bar_is_not_filled_or_complete` | 通过（合成） | 真实供应商缺行与质量报告对照 |
| 成交约束 | `test_nontradable_buy_has_zero_fill`、`test_lower_limit_has_zero_sell_fill`、`test_lot_tick_and_whole_odd_lot`、`test_cash_reservation_and_insufficient_funds` | 通过（合成） | 真实涨跌停价、历史板块规则、券商费用合同 |
| 公司行动和退市 | `test_hand_calculated_five_day_ledger`、`test_unsupported_corporate_action_is_explicit` | 部分 | 送转/拆股/配股、ETF 分红/拆分、退市处置 |
| 成本、容量和差异 | `test_fees_order_minimum_vs_fill_minimum`、`test_open_capacity_uses_past_not_today_volume`、`test_reconcile_identifies_money_quantity_and_missing_fields` | 通过（合成） | 真实费率、跨源差异、性能基线 |
| 无未来信息 | `test_delayed_publication_cannot_trade_previous_open`、`test_future_price_revision_does_not_change_earlier_signal`、`test_unordered_input_replays_identically` | 通过（单修订） | 多修订按可见时点消费 |
| 订单可靠性 | `tests/test_execution.py` 16 项 | 通过（离线） | 实时行情线程、真实回报、官方终端 |
| 隔离与故障恢复 | `test_persistent_stop_and_mode_account_isolation`、`test_single_executor_lock_same_and_other_process`、`test_actual_process_death_releases_lock_but_marks_order_unknown` | 通过（离线） | 跨日切、真实账户/权限、长期运行 |
| 对账、性能和复现 | 烟测双跑一致、`reconcile` matched、`run_manifest.json` 哈希 | 部分 | 华宝账单幂等、性能基线、备份恢复演练的正式记录 |

## 3. 手算基准

初始现金 10,000 元；无滑点；每笔完整成交固定费用 1 元；D1 盘后信号，D2 开盘买 200 股，D3 开盘卖 100 股，D3 登记，D4 除息 0.20 元，D5 付款。

| 交易日 | 动作/事件 | 现金 | 持仓 | 应收 | 收盘价 | 净权益 |
|---|---|---:|---:|---:|---:|---:|
| D1 | 收盘后生成买入信号 | 10,000.00 | 0 | 0 | 10.00 | 10,000.00 |
| D2 | 开盘买 200@10，费用 1 | 7,999.00 | 200 | 0 | 10.00 | 9,999.00 |
| D2 | 规则层尝试卖 100（T+1；由 `test_t1_and_fill_deduplication` 单独验证） | — | — | — | — | 拒绝 |
| D3 | 开盘卖 100@11，费用 1 | 9,098.00 | 100 | 0 | 11.00 | 10,198.00 |
| D3 | 登记日，登记 100 股 | 9,098.00 | 100 | 0 | 11.00 | 10,198.00 |
| D4 | 除息，应收 20 | 9,098.00 | 100 | 20.00 | 10.80 | 10,198.00 |
| D5 | 分红付款 | 9,118.00 | 100 | 0 | 10.80 | 10,198.00 |

可执行核对：

```powershell
.\.venv\Scripts\python.exe -m personal_quant backtest run `
  --config configs/demo.toml --strategy hand_calculated --snapshot demo --stress
```

预期 `summary.final_equity == "10198.00"`、`total_fees == "2.00"`、两个委托全部成交；压力情景为费用翻倍、无可成交容量、信号延后。

## 4. 证据文件

| 路径 | 内容 |
|---|---|
| `evidence/environment.json` | 研究/VeighNa 解释器、包版本、导入检查、磁盘余量 |
| `evidence/network_probe.json` | BaoStock 一日 ETF 原始响应摘要与样本行 |
| `evidence/smoke.json` | 快照、手算、等权、对账的烟测结果 |
| `evidence/VERIFICATION.txt` | CLI 版本、测试、烟测、依赖检查、回滚记录 |
| `evidence/gui/VERIFICATION.txt` | GUI 自检、组件测试、启动检查、回滚记录 |
| `evidence/gui/status.json` | GUI 交付状态与未完成项 |
| `evidence/gui/workbench.png`、`workbench-small.png` | 离屏渲染预览（非桌面点击证据） |
| `evidence/DIFF_FILE.patch`、`evidence/gui/DIFF_FILE.patch` | 变更差异 |
| `evidence/ROLLBACK.sh`、`evidence/gui/ROLLBACK.sh` | 仅恢复指定副本，不触碰资金/快照 |

## 5. 判定规则

- **通过**：有可重复命令、自动化测试或不可变证据，且覆盖合成样本/离线合同。
- **部分**：离线逻辑通过，但真实数据、真实账户、外部规则或长期运行尚未验证。
- **未开始**：没有代码或证据。
- 不把“代码存在”当作“验收通过”；不把“下载成功”当作“数据验收”；不把“模拟账本”当作“券商真实资金”。
- 新增能力必须先补确定性/故障测试，再更新本矩阵和 [milestones](milestones.md)。

## 6. 仍未完成

- BaoStock 20 标的 × 60 交易日覆盖审计、连续 20 日更新观察。
- 限制价、历史板块/ST/退市池、公司行动和真实发布时点。
- 多修订数据消费、VeighNa CTA 同口径对照、P3 因子与滚动样本外。
- 华宝账单、终端权限、程序化报告和实盘灰度。
- 正式性能基线、备份恢复演练记录和桌面点击确认。
