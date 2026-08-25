"""
News Event Tagger — LLM 批量事件标注 (v1.2.3+ Phase 4a)

工作流:
1. 找出还没打标签的 raw_news（LEFT JOIN news_event_tags）
2. 批量喂给 LLM（每批 10 条），让 AI 返回 {tag, sentiment, tickers_affected, reasoning}
3. INSERT OR IGNORE 写 news_event_tags
4. 增量处理：只处理新新闻（每条只标注一次）

设计要点:
- 失败 fallback: LLM 调用失败时跳过该条，下次再试
- 防重复: UNIQUE(news_id, tag) + INSERT OR IGNORE
- 速率控制: 每批 10 条，每条后 sleep 0.1s
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline.global_narrative import _minimax_request, _extract_json  # module-level import for testability

logger = logging.getLogger(__name__)


# 标准事件标签（受控词表）
ALLOWED_TAGS = [
    "earnings-beat",        # 财报超预期
    "earnings-miss",        # 财报不及预期
    "earnings-in-line",     # 财报符合预期
    "ETF-approval",         # ETF 获批
    "ETF-rejection",         # ETF 被拒
    "hack",                  # 安全事件/被黑
    "regulation",            # 监管政策
    "merger",                # 并购
    "ipo",                   # IPO
    "geopolitical",          # 地缘政治
    "macro",                 # 宏观数据（CPI/PMI/就业）
    "central-bank",          # 央行决议
    "supply-shock",          # 供给冲击
    "demand-spike",          # 需求激增
    "earnings-guidance",     # 业绩指引调整
    "product-launch",        # 产品发布
    "executive-change",      # 高管变动
    "lawsuit",               # 诉讼
    "analyst-rating",        # 分析师评级
    "technical-breakout",    # 技术突破
    "volatility-event",     # 波动率异常
]

ALLOWED_SENTIMENTS = ["positive", "negative", "neutral"]


SYSTEM_PROMPT = f"""你是金融新闻事件标注器。读一批新闻，对每条返回 JSON：
- tag: 一个标签 from {ALLOWED_TAGS} (必须严格匹配列表)
- sentiment: positive / negative / neutral
- tickers_affected: 受影响 ticker 列表（yfinance 风格，如 BTC-USD / AAPL / GC=F）
- confidence: 0-1
- reasoning: 一句话解释（中文）

注意：
- 每条新闻最多 2 个 tag（如既是"regulation"又是"central-bank"）
- tickers_affected 留空 [] 如果新闻不涉及具体 ticker

返回格式（严格 JSON）:
{{"results": [
  {{"news_id": "id-1", "tag": "ETF-approval", "sentiment": "positive", "tickers_affected": ["BTC-USD"], "confidence": 0.9, "reasoning": "BTC现货ETF获批将带来大量机构资金"}},
  ...
]}}
只输出 JSON。"""


async def tag_news_batch(news_items: list[dict], batch_size: int = 10) -> list[dict]:
    """批量 LLM 标注。返回 [{news_id, tag, sentiment, tickers_affected, confidence, reasoning}, ...]"""
    # _minimax_request 在模块顶部 import（保证 patch 可生效）

    results = []
    for i in range(0, len(news_items), batch_size):
        batch = news_items[i:i + batch_size]

        # 构造 prompt（system + user 合并，因为 _minimax_request 没有 system 参数）
        items_str = "\n".join([
            f"[{j+1}] news_id={n.get('id', '?')} | title={str(n.get('title', ''))[:200]} | provider={n.get('provider', '')} | lang={n.get('lang', '')}"
            for j, n in enumerate(batch)
        ])

        full_prompt = f"""{SYSTEM_PROMPT}

标注这 {len(batch)} 条新闻:

{items_str}

返回 JSON。"""

        try:
            raw = await _minimax_request(
                prompt=full_prompt,
                max_tokens=2000,
                temperature=0.2,
                timeout=120,
            )
            parsed = _extract_json(raw)
            if not parsed or "results" not in parsed:
                logger.warning("LLM parse failed for batch %d-%d: %s", i, i + len(batch), (raw or "")[:200])
                continue
            for r in parsed["results"]:
                # 校验字段
                if not r.get("news_id") or not r.get("tag"):
                    continue
                if r["tag"] not in ALLOWED_TAGS:
                    logger.warning("invalid tag: %s", r["tag"])
                    continue
                if r.get("sentiment") not in ALLOWED_SENTIMENTS:
                    r["sentiment"] = "neutral"
                if not isinstance(r.get("tickers_affected"), list):
                    r["tickers_affected"] = []
                r["confidence"] = max(0.0, min(1.0, float(r.get("confidence", 0.5))))
                results.append(r)
        except Exception as e:
            logger.warning("tag_news_batch LLM call failed at %d-%d: %s", i, i + len(batch), e)

        # 限速
        await asyncio.sleep(0.1)

    return results


async def get_untagged_news(limit: int = 100) -> list[dict]:
    """从 raw_news 找还没打过 tag 的新闻（LEFT JOIN news_event_tags）。

    返回 [{id, title, provider, lang, published, ...}, ...]
    """
    from db.database import get_db
    async with get_db() as db:
        cur = await db.execute(
            """SELECT n.id, n.title, n.provider, n.lang, n.published, n.symbols
               FROM raw_news n
               LEFT JOIN news_event_tags t ON t.news_id = n.id
               WHERE t.news_id IS NULL
               ORDER BY n.published DESC
               LIMIT ?""",
            (limit,),
        )
        cols = [d[0] for d in cur.description]
        rows = await cur.fetchall()
    return [dict(zip(cols, r)) for r in rows]


async def write_tags(tags: list[dict]) -> int:
    """写 news_event_tags。返回写入行数。"""
    from db.database import get_db
    if not tags:
        return 0
    now = int(time.time())
    written = 0
    async with get_db() as db:
        for t in tags:
            try:
                await db.execute(
                    """INSERT OR IGNORE INTO news_event_tags
                       (news_id, tag, sentiment, tickers_affected, confidence, reasoning, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        t["news_id"],
                        t["tag"],
                        t.get("sentiment", "neutral"),
                        json.dumps(t.get("tickers_affected", []), ensure_ascii=False),
                        float(t.get("confidence", 0.5)),
                        t.get("reasoning", "")[:500],
                        now,
                    ),
                )
                written += 1
            except Exception as e:
                logger.warning("write tag failed for %s: %s", t.get("news_id"), e)
        await db.commit()
    return written


async def run_tagger(limit: int = 100, batch_size: int = 10) -> dict:
    """主入口: 增量标注最近 N 条未标注的新闻。"""
    news = await get_untagged_news(limit=limit)
    if not news:
        return {"ok": True, "tagged": 0, "skipped": 0, "msg": "no untagged news"}

    tags = await tag_news_batch(news, batch_size=batch_size)
    written = await write_tags(tags)
    return {
        "ok": True,
        "considered": len(news),
        "tagged": written,
        "skipped": len(news) - written,
    }


# ── Query helpers (for detail page) ──

async def get_events_for_ticker(ticker: str, days: int = 7) -> list[dict]:
    """查某 ticker 最近 N 天的事件标签。

    tickers_affected 是 JSON array，需 LIKE '%ticker%' 模糊匹配。
    """
    from db.database import get_db
    since_ts = int(time.time()) - days * 86400
    # 简单实现: 读所有最近 N 天的 tag，client 端过滤 ticker
    async with get_db() as db:
        cur = await db.execute(
            """SELECT t.news_id, t.tag, t.sentiment, t.tickers_affected,
                      t.confidence, t.reasoning, t.created_at,
                      n.title, n.published, n.provider, n.lang
               FROM news_event_tags t
               LEFT JOIN raw_news n ON n.id = t.news_id
               WHERE t.created_at >= ?
               ORDER BY n.published DESC
               LIMIT 200""",
            (since_ts,),
        )
        cols = [d[0] for d in cur.description]
        rows = await cur.fetchall()
    results = []
    for r in rows:
        d = dict(zip(cols, r))
        try:
            tickers = json.loads(d.get("tickers_affected") or "[]")
        except Exception:
            tickers = []
        if ticker in tickers or ticker.upper() in [t.upper() for t in tickers]:
            d["tickers_affected"] = tickers
            results.append(d)
    return results