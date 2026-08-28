"""Regression tests for premium snapshot recovery and scheduler safety."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class PremiumRecoveryTest(unittest.TestCase):
    def test_partial_snapshot_is_not_publishable(self):
        from scripts.build_premium_snapshot import should_publish_snapshot

        self.assertFalse(should_publish_snapshot(configured_count=550, fetched_count=31))
        self.assertTrue(should_publish_snapshot(configured_count=550, fetched_count=550))

    def test_category_only_run_cannot_replace_the_all_assets_snapshot(self):
        from scripts.build_premium_snapshot import should_publish_snapshot

        self.assertFalse(
            should_publish_snapshot(
                configured_count=100,
                fetched_count=100,
                category="crypto",
            )
        )

    def test_scheduler_keeps_the_longest_horizon_enabled(self):
        from pipeline import scheduler

        self.assertEqual(scheduler.PREMIUM_SNAPSHOT_DAYS, 500)

    def test_failed_snapshot_can_retry_after_backoff_but_not_forever(self):
        from pipeline.scheduler import premium_snapshot_due

        self.assertTrue(
            premium_snapshot_due(
                now=3 * 3600 + 30 * 60,
                current_hour=3,
                current_minute=30,
                today="2026-08-27",
                last_success_date=None,
                last_attempt_at=0,
                attempt_count=0,
            )
        )
        self.assertFalse(
            premium_snapshot_due(
                now=3 * 3600 + 35 * 60,
                current_hour=3,
                current_minute=35,
                today="2026-08-27",
                last_success_date=None,
                last_attempt_at=3 * 3600 + 30 * 60,
                attempt_count=1,
            )
        )
        self.assertTrue(
            premium_snapshot_due(
                now=3 * 3600 + 40 * 60,
                current_hour=3,
                current_minute=40,
                today="2026-08-27",
                last_success_date=None,
                last_attempt_at=3 * 3600 + 30 * 60,
                attempt_count=1,
            )
        )
        self.assertFalse(
            premium_snapshot_due(
                now=3 * 3600 + 59 * 60,
                current_hour=3,
                current_minute=59,
                today="2026-08-27",
                last_success_date=None,
                last_attempt_at=3 * 3600 + 50 * 60,
                attempt_count=3,
            )
        )


class NewsProcessLockTest(unittest.TestCase):
    def test_second_monitor_process_cannot_acquire_the_same_lock(self):
        import tempfile
        from run import acquire_news_process_lock

        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = os.path.join(temp_dir, "news.lock")
            first = acquire_news_process_lock(lock_path)
            second = acquire_news_process_lock(lock_path)
            try:
                self.assertIsNotNone(first)
                self.assertIsNone(second)
            finally:
                if first is not None:
                    first.close()
                if second is not None:
                    second.close()


class HistoricalSourceIntegrityTest(unittest.TestCase):
    def test_known_crypto_uses_binance_before_yfinance(self):
        from core import price_client

        with patch.object(
            price_client,
            "_fetch_yfinance",
            side_effect=AssertionError("known crypto should use Binance first"),
        ), patch.object(price_client, "_fetch_binance", return_value=60000.0):
            result = price_client.get_close("ETH-USD", "2025-04-09")

        self.assertEqual(result, 60000.0)

    def test_old_crypto_date_does_not_use_current_only_coingecko_fallback(self):
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=None), \
             patch.object(
                 price_client,
                 "_fetch_coingecko",
                 side_effect=AssertionError("CoinGecko current price cannot fill old history"),
             ):
            result = price_client.get_close("BTC-USD", "2025-04-09")

        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
