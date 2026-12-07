# 离线执行合同基础

此模块是 P4 的**离线契约与故障注入雏形**，不是已完成的生产 OMS，也不负责行情撮合。P2 回测仍由 `backtest` 模块负责。

相关文档：[实盘准入与对账](../../../docs/live-gateway.md)、[市场规则与费用](../../../docs/market-rules.md)、[验收矩阵](../../../docs/acceptance.md)。

## 最小示例

```python
from personal_quant.execution import LocalPaperBroker, compare_snapshots

with LocalPaperBroker("local/paper/example.sqlite", initial_cash="10000") as broker:
    order_id = broker.submit({
        "strategy_id": "example", "decision_id": "2026-01-05-close",
        "intent_id": "buy-600000", "instrument_id": "XSHG.600000",
        "side": "BUY", "quantity": 200, "limit_price": "10",
        "fee_reserve": "1",
    })
    # submit 仅持久化意图与冻结资金，尚未成交。
    broker.acknowledge(order_id, "LOCAL-1")
    broker.record_fill(order_id, trade_id="F1", trade_date="2026-01-06",
                       quantity=200, price="10", fee="1")
    snapshot = broker.get_snapshot()  # 现金7999.00；持仓200；可卖0
    assert snapshot["cash"] == "7999.00"
    assert compare_snapshots(snapshot, snapshot)["matched"]
    broker.backup("local/paper/example.backup.sqlite")
```

`ReplayBroker` 使用相同方法，模式固定为 `replay`。每份数据库绑定环境和账户别名，拒绝跨环境、跨账户复用；不加载网络或生产交易通道。

## 接口

| 方法 | 行为 |
|---|---|
| `capabilities()` | 返回环境与已实现的离线能力 |
| `submit(intent)` | 幂等键由环境、账户、策略、决策批次、意图 ID 构成；重复内容返回同一订单 ID，冲突报错 |
| `acknowledge(id, broker_order_id)` | 记录渠道 ID；早到成交后收到确认不回退状态 |
| `record_fill(id, *, trade_id, trade_date, quantity, price, fee='0', channel='LOCAL')` | 事务内更新现金、持仓、冻结、成交与事件；相同成交重放返回 `False` |
| `release_sellable(instrument_id, quantity)` | 市场规则层明确提供已结算可卖总量；不推断交易日 |
| `cancel(id)` / `confirm_cancel(id)` | 请求进入待撤；确认后释放剩余冻结，仍接受迟到成交事实 |
| `mark_unknown(id, reason)` | 进入未知状态并关闭新单入口 |
| `stop()` / `resume()` | 停单开关持久化；存在待恢复状态时拒绝恢复新单 |
| `get_snapshot()` | 返回现金、冻结、可用现金、费用、持仓、订单、成交、模式与停止状态 |
| `recover(authoritative_snapshot)` | 完整性、账户环境、资金、持仓、成交、订单内容一致时解除未知状态；不覆盖账本、不自动补造成交 |
| `subscribe_events(after_sequence=0)` | 按持久序号读取已归一事件；是离线轮询而非实时网络订阅 |
| `backup(path)` | 使用 SQLite 在线备份接口生成一致副本 |
| `close()` / 上下文管理器 | 关闭连接并释放操作系统单写者锁 |

`compare_snapshots(expected, actual)` 是只读函数，要求两份快照显式 `complete=True`；逐项返回 `matched` 和 `differences`。金额按人民币分比较，数量与成交 ID 精确比较。命令行不得把查询失败产生的空对象当作已对平。

## 故障恢复

重开数据库时，所有非终态订单标记为 `UNKNOWN`，冻结继续保留。空查询、部分查询、未确认状态、缺失成交或订单身份冲突均保持新单关闭。先补齐真实的模拟成交事件，再传入完整渠道快照；停止开关不会因恢复而自动关闭。单写者使用操作系统文件锁，进程死亡后释放锁，不删除历史账本。

## 已验证

`tests/test_execution.py`：16 项通过，涵盖提交不等于成交、提交幂等冲突、早到/重复成交、买入可卖冻结、手算买卖现金、部分成交撤单竞态、迟到成交导致预算不足时停单、重启未知与完整对账、离线撤单恢复、停单跨重启、环境账户隔离、同进程/跨进程单写者、备份恢复、差异定位、失败事务原子性、实际子进程异常退出、跨日期/渠道成交键、事件序号续读。

验证命令：`.\.venv\Scripts\python.exe -m pytest tests/test_execution.py -q --basetemp local/execution-tmp`。

## 尚未验收

- 未接券商、SDK、实时行情或华宝实际账单；没有外部网络线程、回调重连或官方终端验证。
- 此层只检查基本数量、限价、预算和可卖量；交易日历、最小申报单位、价格步长、上市状态、涨跌停、订单名义额/敞口/频次限制需由市场与风险入口统一执行。
- 日切和 T+1 释放由调用方明确驱动；此实现没有自动会话日历、T+0 产品识别、费用税率引擎、持仓成本或公司行动处理。
- 恢复快照为测试用规范化结构，尚无真实渠道分页完整性、快照时间新鲜度或跨交易日会话校验；现有测试不等同于完成这些条件。
- 未验证生产级吞吐、多机写入或全部异常输入；SQLite 单写者只适用于本机执行进程。迟到成交可产生负可用额并停单，需人工或上层恢复流程处理，不会伪造资金消除差异。
- 幂等事件保留规范化字段，不是券商原始报文归档；完整原始报文与版本映射仍属适配器后续工作。
