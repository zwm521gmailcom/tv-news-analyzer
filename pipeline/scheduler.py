import asyncio
import time
from typing import Optional
from config import settings
from db.repository import NewsRepository
from core.fetcher import TradingViewFetcher
from core.cookie_manager import CookieManager
from pipeline.orchestrator import Orchestrator
from display.console import ConsoleDisplay

PREMIUM_SNAPSHOT_DAYS = 500
PREMIUM_SNAPSHOT_RETRY_INTERVAL_SECONDS = 10 * 60
PREMIUM_SNAPSHOT_MAX_ATTEMPTS = 3


def premium_snapshot_due(
    *,
    now: int,
    current_hour: int,
    current_minute: int,
    today: str,
    last_success_date: Optional[str],
    last_attempt_at: int,
    attempt_count: int,
) -> bool:
    """Whether the bounded 03:30 snapshot window should run now."""
    if current_hour != 3 or current_minute < 30:
        return False
    if last_success_date == today:
        return False
    if attempt_count >= PREMIUM_SNAPSHOT_MAX_ATTEMPTS:
        return False
    return last_attempt_at <= 0 or now - last_attempt_at >= PREMIUM_SNAPSHOT_RETRY_INTERVAL_SECONDS


def _result_status(result: dict) -> tuple[str, str]:
    """Convert a cycle result into the persisted monitoring status."""
    if not isinstance(result, dict) or not result.get("ok", False):
        return "fail", str((result or {}).get("error", "cycle_failed"))
    return "ok", ""


def _record_run(key: str, status: str, error: str = "", duration_ms: Optional[int] = None) -> None:
    """Persist last-run status to system_state for monitoring.

    Writes last_run_{key}_at / _status / _fail_count / _duration_ms (optional).
    On 3 consecutive failures, sets last_run_alert='1'.
    """
    from core.risk_guard import _db_path
    import sqlite3

    try:
        with sqlite3.connect(_db_path(), timeout=5) as conn:
            now_ts = int(time.time())
            conn.execute(
                "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_{key}_at", str(now_ts), now_ts),
            )
            conn.execute(
                "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_{key}_status", status, now_ts),
            )
            if duration_ms is not None:
                conn.execute(
                    "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (f"last_run_{key}_duration_ms", str(int(duration_ms)), now_ts),
                )
            if status != "ok":
                # bump fail count
                row = conn.execute(
                    "SELECT value FROM system_state WHERE key=?",
                    (f"last_run_{key}_fail_count",),
                ).fetchone()
                count = int(row[0]) + 1 if row else 1
                conn.execute(
                    "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (f"last_run_{key}_fail_count", str(count), now_ts),
                )
                if count >= 3:
                    conn.execute(
                        "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                        ("last_run_alert", "1", now_ts),
                    )
                if error:
                    conn.execute(
                        "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                        (f"last_run_{key}_error_msg", error[:500], now_ts),
                    )
            else:
                # reset fail count on success
                conn.execute(
                    "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (f"last_run_{key}_fail_count", "0", now_ts),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (f"last_run_{key}_error_msg", "", now_ts),
                )
                remaining = conn.execute(
                    """SELECT COUNT(*) FROM system_state
                       WHERE key LIKE 'last_run_%_fail_count' AND CAST(value AS INTEGER) > 0"""
                ).fetchone()[0]
                conn.execute(
                    "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    ("last_run_alert", "1" if remaining else "0", now_ts),
                )
            conn.commit()
    except Exception as ex:
        print(f"[Scheduler] _record_run({key}) failed: {ex}")


class Scheduler:
    """新闻轮询调度器"""

    def __init__(self, repo: NewsRepository, fetcher: TradingViewFetcher,
                 display: ConsoleDisplay, cookie_manager: Optional[CookieManager] = None):
        self.repo = repo
        self.fetcher = fetcher
        self.display = display
        self.orchestrator = Orchestrator(repo, display, fetcher)
        self._stop_event = asyncio.Event()
        self._price_fetcher = None
        if settings.ENABLE_PRICE_TRACKER and cookie_manager:
            from core.ws_fetcher import TVPriceFetcher
            self._price_fetcher = TVPriceFetcher(cookie_manager)

    async def run(self):
        """启动并发协程"""
        self.display.show_startup()
        coros = [self._poll_loop(), self._hourly_ai_loop()]
        if self._price_fetcher:
            coros.append(self._price_fetcher.run())
        await asyncio.gather(*coros)

    async def _poll_loop(self):
        """每 POLL_INTERVAL_SECONDS 秒轮询一次新闻"""
        for lang in settings.TV_FETCH_LANGS:
            saved = await self.repo.get_state(f"last_published_{lang}")
            if saved:
                self.fetcher._last_published[lang] = int(saved)

        while not self._stop_event.is_set():
            start = time.monotonic()
            try:
                news_list = await self.fetcher.fetch_all_langs()
                inserted = await self.orchestrator.process_news_batch(news_list)
                await self.repo.set_state("last_poll_time", str(int(time.time())))
                for lang, ts in self.fetcher._last_published.items():
                    await self.repo.set_state(f"last_published_{lang}", str(ts))
                self.display.show_poll_result(len(news_list), inserted)
            except Exception as e:
                print(f"[Scheduler] 轮询异常: {e}")

            elapsed = time.monotonic() - start
            wait = max(0.0, settings.POLL_INTERVAL_SECONDS - elapsed)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass

    def stop(self):
        self._stop_event.set()
        if self._price_fetcher:
            asyncio.create_task(self._price_fetcher.stop())

    async def run_once(self):
        """单次执行（--once 模式）"""
        self.display.show_startup()
        news_list = await self.fetcher.fetch_all_langs()
        inserted = await self.orchestrator.process_news_batch(news_list)
        self.display.show_poll_result(len(news_list), inserted)
        print(f"[Scheduler] 单次完成，获取 {len(news_list)} 条，新增 {inserted} 条")

    async def _hourly_ai_loop(self):
        """
        AI 叙事生成调度：
        - 每 6 小时：全局叙事（24h 窗口）
        - 每天 04:00：4 个周期洞察（daily / 3day / weekly / monthly）+ 板块预测
        - Ollama ai_narrator 已废弃，hour 粒度叙事不再生成
        """
        last_global_run = 0  # 上次全局叙事时间戳
        last_period_run_date = None  # 上次跑周期洞察的日期（YYYY-MM-DD）
        last_trade_advisor_date = None  # 上次跑 AI 自主交易 Advisor 的日期
        last_reflector_date = None  # 上次跑 AI 自我反思的日期
        last_premium_snapshot_date = None  # 上次跑资产溢价 snapshot 的日期
        premium_snapshot_attempt_date = None
        premium_snapshot_last_attempt_at = 0
        premium_snapshot_attempts = 0

        from config import settings as _settings
        reflector_hour = int(getattr(_settings, "TRADE_REFLECTOR_HOUR", 23))
        review_interval_hours = int(getattr(_settings, "TRADE_REVIEW_INTERVAL_HOURS", 6))

        while not self._stop_event.is_set():
            now = int(time.time())
            today_str = time.strftime("%Y-%m-%d", time.localtime(now))
            current_hour = int(time.strftime("%H", time.localtime(now)))
            current_minute = int(time.strftime("%M", time.localtime(now)))

            if premium_snapshot_attempt_date != today_str:
                premium_snapshot_attempt_date = today_str
                premium_snapshot_last_attempt_at = 0
                premium_snapshot_attempts = 0

            # 每 6 小时跑全局叙事 + AI 持仓 Review
            if now - last_global_run >= 6 * 3600:
                print(f"[Scheduler] 触发全局叙事生成...")
                _gn_t0 = time.monotonic()
                try:
                    from pipeline.global_narrative import run_global_narrative
                    await run_global_narrative(lookback_hours=24)
                    last_global_run = now
                    print(f"[Scheduler] 全局叙事生成完成")
                    _record_run("global_narrative", "ok", duration_ms=int((time.monotonic() - _gn_t0) * 1000))
                except Exception as e:
                    print(f"[Scheduler] 全局叙事生成失败: {e}")
                    _record_run("global_narrative", "fail", str(e), duration_ms=int((time.monotonic() - _gn_t0) * 1000))

                # v1.2: AI 持仓 Review + Closer (每 6h 跟 global_narrative 同步)
                _rv_t0 = time.monotonic()
                try:
                    from pipeline.trade_orchestrator import run_review_cycle
                    review_result = await run_review_cycle()
                    print(f"[Scheduler] AI 持仓 Review: {review_result}")
                    rv_status, rv_error = _result_status(review_result)
                    _record_run("review", rv_status, rv_error, duration_ms=int((time.monotonic() - _rv_t0) * 1000))
                except Exception as e:
                    print(f"[Scheduler] AI 持仓 Review 失败: {e}")
                    _record_run("review", "fail", str(e), duration_ms=int((time.monotonic() - _rv_t0) * 1000))

            # 每天 04:00 跑 4 个周期洞察 + 紧接着 04:01 跑 AI Advisor + Executor
            if current_hour == 4 and last_period_run_date != today_str:
                print(f"[Scheduler] 触发多周期洞察（04:00 例行）...")
                # v1.2.3+: 资产溢价 snapshot 已在 03:30 跑过（last_premium_snapshot_date 已更新）
                _pi_t0 = time.monotonic()
                try:
                    from pipeline.period_insights import get_all_periods
                    result = await get_all_periods()
                    for period, r in result.get("periods", {}).items():
                        status = "OK" if r.get("ok") else f"FAIL: {r.get('error')}"
                        print(f"[Scheduler] 周期 {period}: {status}")
                    last_period_run_date = today_str
                    _record_run("period_insights", "ok", duration_ms=int((time.monotonic() - _pi_t0) * 1000))
                except Exception as e:
                    print(f"[Scheduler] 多周期洞察失败: {e}")
                    last_period_run_date = today_str  # 失败也标记，避免每分钟重试
                    _record_run("period_insights", "fail", str(e), duration_ms=int((time.monotonic() - _pi_t0) * 1000))

                # v1.2: 跑 AI Advisor + Executor (接 4 period 之后)
                if last_trade_advisor_date != today_str:
                    print(f"[Scheduler] 触发 AI 自主交易 cycle (Advisor + Executor)...")
                    _td_t0 = time.monotonic()
                    try:
                        from pipeline.trade_orchestrator import run_daily_cycle
                        trade_result = await run_daily_cycle(decision_date=today_str)
                        print(f"[Scheduler] AI 自主交易: {trade_result}")
                        td_status, td_error = _result_status(trade_result)
                        _record_run("trade_daily", td_status, td_error, duration_ms=int((time.monotonic() - _td_t0) * 1000))
                    except Exception as e:
                        print(f"[Scheduler] AI 自主交易 cycle 失败: {e}")
                        _record_run("trade_daily", "fail", str(e), duration_ms=int((time.monotonic() - _td_t0) * 1000))
                    last_trade_advisor_date = today_str

            # v1.2.4+: 03:30 起最多尝试 3 次，每次间隔 10 分钟；失败不
            # 覆盖旧快照，也不把当天标记为成功，避免一次网络抖动静默跳过整天。
            if premium_snapshot_due(
                now=now,
                current_hour=current_hour,
                current_minute=current_minute,
                today=today_str,
                last_success_date=last_premium_snapshot_date,
                last_attempt_at=premium_snapshot_last_attempt_at,
                attempt_count=premium_snapshot_attempts,
            ):
                premium_snapshot_attempts += 1
                premium_snapshot_last_attempt_at = now
                print(
                    f"[Scheduler] 触发资产溢价 snapshot（03:30 例行，第 {premium_snapshot_attempts}/"
                    f"{PREMIUM_SNAPSHOT_MAX_ATTEMPTS} 次，200/300/365/400/500 天）..."
                )
                _ps_t0 = time.monotonic()
                try:
                    from scripts.build_premium_snapshot import main_async as premium_main_async
                    import argparse
                    from types import SimpleNamespace
                    args = SimpleNamespace(
                        db=None, category=None, days=PREMIUM_SNAPSHOT_DAYS, snapshot_date=None,
                        once=True, dry_run=False, no_sleep=True, verbose=False,
                    )
                    ps_result = await premium_main_async(args)
                    if not isinstance(ps_result, dict):
                        raise RuntimeError("premium snapshot returned no run report")
                    if not ps_result.get("published"):
                        raise RuntimeError(
                            "premium snapshot not published "
                            f"(coverage={ps_result.get('total_ok', 0)}, "
                            f"skipped={ps_result.get('skipped', 0)})"
                        )
                    print(f"[Scheduler] 资产溢价 snapshot: {ps_result.get('wrote', 0)} 写入 / {ps_result.get('skipped', 0)} 跳过")
                    last_premium_snapshot_date = today_str
                    _record_run("premium_snapshot", "ok", duration_ms=int((time.monotonic() - _ps_t0) * 1000))
                except Exception as e:
                    print(f"[Scheduler] 资产溢价 snapshot 失败: {e}")
                    _record_run("premium_snapshot", "fail", str(e), duration_ms=int((time.monotonic() - _ps_t0) * 1000))

            # v1.2: 每天 reflector_hour 跑 AI 自我反思
            if current_hour == reflector_hour and last_reflector_date != today_str:
                print(f"[Scheduler] 触发 AI 自我反思 ({reflector_hour}:00)...")
                _tr_t0 = time.monotonic()
                try:
                    from pipeline.trade_reflector import run_reflection
                    reflect_result = await run_reflection(adjustment_date=today_str)
                    print(f"[Scheduler] AI 自我反思: {reflect_result}")
                    tr_status, tr_error = _result_status(reflect_result)
                    _record_run("trade_reflector", tr_status, tr_error, duration_ms=int((time.monotonic() - _tr_t0) * 1000))
                except Exception as e:
                    print(f"[Scheduler] AI 自我反思失败: {e}")
                    _record_run("trade_reflector", "fail", str(e), duration_ms=int((time.monotonic() - _tr_t0) * 1000))
                last_reflector_date = today_str

            # 每分钟检查一次
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass
