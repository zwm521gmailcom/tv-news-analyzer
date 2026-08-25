# 资产溢价中文名称列设计

**目标：** 在资产溢价页面为标的增加稳定的中文名称列，同时保留原始 Ticker 作为唯一技术标识。

## 方案

- 在 `core/ticker_names_zh.py` 维护 yfinance ticker → 中文名称的静态映射。
- 映射函数对未知 ticker 返回 `—`，不阻塞页面，也不发起外部请求。
- `/api/premium/summary`、`/api/premium/by_category` 和 `/api/premium/snapshot_at` 返回 `name_zh`。
- Top 5 列表和类别标的列表均显示中文名称；主列表列顺序为 `# / 中文名称 / Ticker / Price / 均线 / 溢价`。
- 详情弹窗标题同时显示中文名称和 Ticker；历史序列接口保留 ticker 语义，不修改数据库结构。

## 数据边界

映射覆盖当前项目内置 12 类资产的静态标的；动态加入且未维护的 ticker 显示 `—`。名称映射属于展示层元数据，不写入 `asset_premium`，因此不影响历史快照和现有数据迁移。

## 测试

- 静态映射：已知 ticker、未知 ticker 和空 ticker。
- API：summary Top 5、by_category、snapshot_at 均返回 `name_zh`。
- 前端：中文名称列存在，JS 语法检查通过，浏览器页面可加载并显示数据。
