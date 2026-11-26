# Codex Luna 日频自动化运行手册

## 目的

`codex_automation` 将网站与 AI 推理解耦：网站和本地服务负责采集新闻、生成任务包、校验结果和事务提交；Codex 本地任务负责读取任务包并生成结果文件。网站不需要 OpenAI API key，也不会在该模式下调用过期的 MiniMax 推理入口。

一次日频运行的边界固定为：

```text
prepare → task.json → Codex Luna High → result.json → validate/commit → receipt.json
```

任务目录位于 `data/ai_jobs/<run_id>/`，运行状态和哈希位于 SQLite 的 `ai_job_runs`。业务表中的洞察、决策、持仓、平仓历史和反思记录会保存同一个 `run_id`，便于从页面数据追溯到原始任务包。

## 配置

在本机 `.env` 中设置：

```dotenv
AI_EXECUTION_MODE=codex_automation
CODEX_MODEL=gpt-5.6-luna
CODEX_REASONING_EFFORT=high
AI_TASK_ROOT=
```

修改后重启 News/Web 服务：

```bash
bash tvnews.sh restart
```

每天约 04:05（Asia/Shanghai）运行一个本地 Codex 项目任务。任务使用 Codex 登录态，不把 API key 放入网站配置。Mac 必须开机且 Codex 本地任务可运行；否则本轮会保留失败状态并按失败通知策略提醒。

## 手动检查

项目自带 Python 优先使用 `venv/bin/python3`，其次使用 `.venv/bin/python`：

```bash
venv/bin/python3 scripts/run_codex_daily_cycle.py prepare
venv/bin/python3 scripts/run_codex_daily_cycle.py status
venv/bin/python3 scripts/run_codex_daily_cycle.py commit --run-id <run_id>
```

`prepare` 只会生成不可变任务包，不会调用模型或写入交易业务表。相同业务日期、相同输入截止时间重复执行会返回 `already_running` 或 `already_completed`，不会重复下单。

网站也提供只准备任务包的接口：

```text
GET  /api/ai/jobs/latest
GET  /api/ai/jobs/history?limit=20
POST /api/ai/jobs/queue
```

`queue` 在 `codex_automation` 下只负责准备任务；它不会在 HTTP 请求线程内调用模型、开仓或平仓。旧的 MiniMax 生成接口会返回 `codex_automation_mode`，防止 provider 误调用。

## Codex 任务要求

任务只能读取同一 `run_id` 目录中的 `task.json`，并在该目录写入 `result.json`。结果必须保留：

- 完整的 protocol、版本、`run_id`、`input_hash`、模型和推理强度；
- 全局叙事、四周期洞察、Closer、交易总结、Reflection、决策六个部分；
- 只引用任务包中已有的新闻 ID、历史 ID、持仓 ID 和 ticker；
- 对已存在的 open position 使用精确 `position_id`；建议持有时输出 `holding_advice/hold`，确有证据才平仓；
- 新开仓数量服从任务包中的风险限额。

结果生成后必须运行 `commit`。导入器会在单事务中校验哈希、时间序列、引用、动作、价格和风险限额；任何失败都回滚本轮业务写入，并把错误写到 `ai_job_runs`，不会通过修改数据库或删除历史来“修复”。

## 故障处理

1. 先看 `GET /api/ai/jobs/latest` 或 `scripts/run_codex_daily_cycle.py status`，记录 `run_id`、状态、错误和重试次数。
2. 检查 `data/ai_jobs/<run_id>/task.json` 是否存在且与台账中的 `input_hash` 一致。
3. 若结果校验失败，不要手工改 SQLite；修正结果文件后只在同一 run 目录重新提交，或等待下一业务日自动运行。
4. `failed` 或过期的活动状态会由下一次相同输入的 `prepare` 安全重试；`succeeded` 状态不可重复提交。
5. 如需暂时停用 AI，使用交易页面的紧急暂停；不要删除 `ai_job_runs`、交易历史、原始新闻或备份。

## 切回旧 provider

将 `.env` 改为 `AI_EXECUTION_MODE=minimax` 并重启服务即可恢复旧的进程内 provider 调度。切换只改变后续执行边界，不删除、不覆盖已有新闻、洞察、决策、持仓或交易历史。
