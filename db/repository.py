import json
import time
import aiosqlite
from typing import Optional
from db.models import RawNews


class NewsRepository:
    def __init__(self, db: aiosqlite.Connection):
        self.db = db

    # ── 原始新闻 ─────────────────────────────────────────────

    async def save_news_batch(self, news_list: list[RawNews]) -> int:
        """批量写入，INSERT OR IGNORE 防重复，返回实际新增数量"""
        inserted = 0
        for n in news_list:
            cur = await self.db.execute(
                """INSERT OR IGNORE INTO raw_news
                   (id, title, short_desc, urgency, provider, published,
                    symbols, story_body, is_flash, lang, market,
                    sector, corp_activity, country,
                    fetched_at, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (n.id, n.title, n.short_desc, n.urgency, n.provider,
                 n.published, json.dumps(n.symbols), n.story_body,
                 int(n.is_flash), n.lang, n.market,
                 n.sector, n.corp_activity, n.country,
                 n.fetched_at, n.raw_json)
            )
            if cur.rowcount:
                inserted += 1
        await self.db.commit()
        return inserted

    async def save_story_body(self, news_id: str, body: str) -> None:
        """回写正文内容"""
        await self.db.execute(
            "UPDATE raw_news SET story_body = ? WHERE id = ?",
            (body, news_id)
        )
        await self.db.commit()

    async def get_news_without_body(self, limit: int = 200) -> list[tuple[str, str]]:
        """返回 story_body 为空的 (id, lang) 列表，按发布时间倒序"""
        cur = await self.db.execute(
            """SELECT id, lang FROM raw_news
               WHERE story_body IS NULL OR length(story_body) < 5
               ORDER BY published DESC LIMIT ?""",
            (limit,)
        )
        return [(row[0], row[1]) for row in await cur.fetchall()]

    async def exists(self, news_id: str) -> bool:
        cur = await self.db.execute(
            "SELECT 1 FROM raw_news WHERE id=?", (news_id,)
        )
        return await cur.fetchone() is not None

    async def filter_new_ids(self, ids: list[str]) -> list[str]:
        """返回 ids 中尚未存入 DB 的部分"""
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        cur = await self.db.execute(
            f"SELECT id FROM raw_news WHERE id IN ({placeholders})", ids
        )
        existing = {row[0] for row in await cur.fetchall()}
        return [i for i in ids if i not in existing]

    # ── 系统状态 ──────────────────────────────────────────────

    async def set_state(self, key: str, value: str):
        await self.db.execute(
            """INSERT INTO system_state (key, value, updated_at) VALUES (?,?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,
               updated_at=excluded.updated_at""",
            (key, value, int(time.time()))
        )
        await self.db.commit()

    async def get_state(self, key: str, default: str = "") -> str:
        cur = await self.db.execute(
            "SELECT value FROM system_state WHERE key=?", (key,)
        )
        row = await cur.fetchone()
        return row["value"] if row else default

    # ── 查询（CLI 用）────────────────────────────────────────

    async def query_raw_news(
        self,
        hours: int = 24,
        lang: Optional[str] = None,
        market: Optional[str] = None,
        symbol: Optional[str] = None,
        limit: int = 20
    ) -> tuple[list[dict], int]:
        """
        查询原始新闻。
        返回 (rows, total_count)，total_count 是不限 limit 的总匹配数。
        """
        since = int(time.time()) - hours * 3600
        conditions = ["published >= ?"]
        params: list = [since]
        if lang:
            conditions.append("lang=?")
            params.append(lang)
        if market:
            conditions.append("market=?")
            params.append(market)
        if symbol:
            conditions.append("symbols LIKE ?")
            params.append(f"%{symbol}%")
        where = " AND ".join(conditions)

        cnt_cur = await self.db.execute(
            f"SELECT COUNT(*) FROM raw_news WHERE {where}", params
        )
        total = (await cnt_cur.fetchone())[0]

        cur = await self.db.execute(
            f"""SELECT id, title, short_desc,
                       lang, market, urgency, provider, published,
                       symbols, is_flash
                FROM raw_news
                WHERE {where}
                ORDER BY published DESC
                LIMIT ?""",
            params + [limit]
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]
