# 决策优先模拟交易设计

## 目标

让模拟交易严格按照 Advisor 的最新日决策维护持仓：`recommendation/open` 才能开仓，`holding_advice/hold` 保持当前仓位，`holding_advice/close` 才能按决策平仓。Closer 只负责周期性检查硬风控，不再因为 horizon 到期或自身 AI 评估覆盖有效的持有决策。

## 现状问题

- Closer 将 `daily=1d`、`3day=3d` 等 horizon 直接作为强制平仓条件。
- Closer 每 6 小时独立调用 AI，可能在 Advisor 当日建议 `hold` 后自行平仓。
- Advisor 的持有建议目前只是审计记录，未参与持仓状态更新。
- 持仓天数只按日期差计算，跨午夜即可增加一天，不能代表完整持有时长。

## 设计

### 决策状态机

1. Advisor 每日生成本轮 `recommendation` 和每个 open position 的 `holding_advice`。
2. Executor 只执行本轮最新 `recommendation/open`，并保持当前的幂等与风险限额检查。
3. Daily cycle 在 Advisor 写入持有建议后，按本轮最新建议同步持仓：
   - `hold`：不改动 open position。
   - `close`：关闭对应 open position，原因标记为 `advisor_decision`。
   - 其他或缺失建议：不自动平仓，保留 open position 并记录降级状态。
4. Closer 每 6 小时只执行硬风控：止损、价格异常和账户熔断。horizon 仅用于提供上下文，不得单独触发平仓；Closer 的 AI `close` 结果不直接改变持仓。

### 数据完整性

- 不删除既有决策、持仓或成交历史。
- 每次平仓保留 `trade_history`，并在 `exit_reason` 中区分 `advisor_decision` 与硬风控原因。
- 每次平仓在 `trade_positions.close_decision_id` 留存实际执行的平仓决策；硬风控或手工平仓允许为空，但必须通过 `exit_reason` 标明来源。
- 每条持仓建议应用完成后，将 `trade_decisions.status` 标记为 `executed`，并写入 `executed_position_id`；未能应用的建议标记为 `skipped` 或 `failed`。
- 同一决策重复重跑必须幂等，不得重复创建 position 或 history。
- 同一 `position_id` 的持有建议只把最新一条作为当前判断；重启或重跑产生的旧建议保留审计，并标记为 `superseded`，不能重复计入当前持仓建议。
- Advisor 的持有建议必须关联当前 `position_id`；仓位已关闭时不写入新的有效持有建议。
- 调度器的每日运行门闩从 `system_state` 恢复，服务在 04:00 后重启不会重复生成当日洞察或 Advisor 决策。

### 展示

交易页面继续显示当前持仓和历史记录，同时明确平仓原因、平仓决策 ID 和执行状态：Advisor 决策平仓、止损、价格异常或账户熔断。历史 `holding_advice` 仍是决策审计记录，不作为待执行开仓订单。

## 测试策略

- 单元测试覆盖：`hold` 不平仓、`close` 平对应仓位、缺失建议不平仓、Closer 不因 horizon 平仓、硬止损仍然平仓。
- 编排测试覆盖：Advisor → Executor → 决策同步的顺序，以及重复运行不重复开/平仓。
- 保留现有交易、回放和 API/UI 回归测试。
- 完成后运行全量测试、Python/JavaScript 语法检查、服务健康检查和 `/trade` 页面验证；页面应同时显示当前持仓数与最新有效持有建议数。
