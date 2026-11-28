import asyncio
import time
from typing import Optional
from config import settings
from db.repository import NewsRepository
from core.fetcher import TradingViewFetcher
from core.cookie_manager import CookieManager
from pipeline.orchestrator import Orchestrator
from display.console import ConsoleDisplay
from pipeline import intel_auto, intel_classify_run, intel_schedule_run



def _result_status(result: dict) -> tuple[str, str]:
    """Convert a cycle result into the persisted monitoring status."""
    if not isinstance(result, dict) or not result.get("ok", False):
        return "fail", str((result or {}).get("error", "cycle_failed"))
    return "ok", ""


def _load_intel_state() -> dict:
    try:
        return intel_auto.load_state()
    except Exception:
        return {}


def _persist_intel_state(result: dict) -> None:
    """Best-effort log line; state itself is written inside run_once."""
    try:
        status = "ok" if result.get("ok") else f"fail:{result.get('stage')}"
        print(f"[Scheduler] 情报状态 {status}")
    except Exception:
        pass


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

    def _build_coros(self) -> list:
        """Which background loops to run. Kept separate so tests can assert it."""
        coros = [self._poll_loop]
        if self._price_fetcher:
            coros.append(self._price_fetcher.run)
        if intel_classify_run.is_enabled():
            coros.append(self._intel_classify_loop)
        if intel_schedule_run.is_enabled():
            coros.append(self._intel_schedule_loop)
        if intel_auto.is_enabled():
            coros.append(self._intel_auto_loop)
        return coros

    async def run(self):
        """启动并发协程"""
        self.display.show_startup()
        await asyncio.gather(*(factory() for factory in self._build_coros()))

    async def _intel_classify_loop(self):
        """话题分类增量循环（默认每 2 小时）。

        与推演循环一样必须自己吞掉所有异常：分类失败只是话题页数据陈旧，
        绝不能让新闻采集停摆。
        """
        # 首次启动立即跑一次，避免重启后要等满一个间隔。
        first = True
        while not self._stop_event.is_set():
            try:
                if not first:
                    interval = max(1, int(getattr(settings, "INTEL_CLASSIFY_INTERVAL_H", 2)))
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=interval * 3600)
                        break
                    except asyncio.TimeoutError:
                        pass
                first = False
                result = await asyncio.to_thread(intel_classify_run.run_once)
                if result.get("ok"):
                    if result.get("classified"):
                        print(f"[Scheduler] 话题分类 +{result['classified']}"
                              f" / {result['events']} 事件")
                else:
                    print(f"[Scheduler] 话题分类失败(已忽略): {result.get('error')}")
            except Exception as e:
                print(f"[Scheduler] 话题分类循环异常(已忽略): {e}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=300)
                except asyncio.TimeoutError:
                    pass

    async def _intel_schedule_loop(self):
        """新闻抽取日程循环（默认每 6 小时）。

        前瞻线索只占约 2%，跑得密意义不大；但抽出的日程时效很短，
        跑得稀会「抽出来就过期」。失败同样只记状态，不影响新闻采集。
        """
        first = True
        while not self._stop_event.is_set():
            try:
                if not first:
                    interval = max(1, int(getattr(settings, "INTEL_SCHEDULE_INTERVAL_H", 6)))
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=interval * 3600)
                        break
                    except asyncio.TimeoutError:
                        pass
                first = False
                result = await asyncio.to_thread(intel_schedule_run.run_once)
                if result.get("ok"):
                    if result.get("persisted"):
                        print(f"[Scheduler] 日程抽取 +{result['persisted']}"
                              f" / {result['candidates']} 候选")
                else:
                    print(f"[Scheduler] 日程抽取失败(已忽略): {result.get('error')}")
            except Exception as e:
                print(f"[Scheduler] 日程抽取循环异常(已忽略): {e}")
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=300)
                except asyncio.TimeoutError:
                    pass

    async def _intel_auto_loop(self):
        """每日一次情报推演（默认关闭，INTEL_AUTO_RUN=true 才启用）。

        本循环**必须自己吞掉所有异常**：推理失败绝不能影响新闻轮询。
        每次失败都会记进 system_state，并标记当天已尝试，避免整日重试风暴。
        """
        while not self._stop_event.is_set():
            try:
                state = _load_intel_state()
                if intel_auto.is_due(last_run_date=state.get(intel_auto.STATE_LAST_DATE)):
                    print("[Scheduler] 情报自动推演开始")
                    result = await asyncio.to_thread(intel_auto.run_once)
                    _persist_intel_state(result)
                    if result.get("ok"):
                        print(f"[Scheduler] 情报推演完成 · {result.get('imported')}")
                    else:
                        print(f"[Scheduler] 情报推演失败({result.get('stage')}): {result.get('error')}")
            except Exception as e:
                # Never propagate: news polling is the backbone.
                print(f"[Scheduler] 情报自动循环异常(已忽略): {e}")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=60.0)
            except asyncio.TimeoutError:
                pass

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

