"""
Tests for core.rate_limiter (v1.2.3+).

覆盖:
- _RateLimiter: 单调保证（min_interval 内不通过）
- coingecko_throttle / binance_throttle 等公共 API：throttle 后 sleep 合理
- reset_for_tests：测试间隔离
- 线程安全：并发调用不会双跑
"""
import os
import sys
import time
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestRateLimiterBasic(unittest.TestCase):
    """_RateLimiter 基本行为。"""

    def setUp(self):
        from core.rate_limiter import reset_for_tests, _LIMITERS
        reset_for_tests()

    def test_first_call_no_wait(self):
        """首次调用不 sleep"""
        from core.rate_limiter import _RateLimiter
        lim = _RateLimiter(min_interval_sec=0.5)
        t0 = time.monotonic()
        lim.wait()
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.1)  # 几乎瞬时

    def test_second_call_waits(self):
        """第二次调用在 min_interval 内会 wait"""
        from core.rate_limiter import _RateLimiter
        lim = _RateLimiter(min_interval_sec=0.2)
        lim.wait()
        t0 = time.monotonic()
        lim.wait()
        elapsed = time.monotonic() - t0
        # 应该至少等 0.2s
        self.assertGreaterEqual(elapsed, 0.15)  # 留点误差

    def test_three_calls_sequential(self):
        """3 次连续调用总时间 ≥ 2 * min_interval"""
        from core.rate_limiter import _RateLimiter
        lim = _RateLimiter(min_interval_sec=0.1)
        t0 = time.monotonic()
        for _ in range(3):
            lim.wait()
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 0.18)  # 2 * 0.1 = 0.2，留误差

    def test_thread_safe(self):
        """并发调用不破"""
        from core.rate_limiter import _RateLimiter
        lim = _RateLimiter(min_interval_sec=0.05)
        call_count = 0
        lock = threading.Lock()

        def worker():
            nonlocal call_count
            for _ in range(3):
                lim.wait()
                with lock:
                    call_count += 1

        threads = [threading.Thread(target=worker) for _ in range(4)]
        t0 = time.monotonic()
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        elapsed = time.monotonic() - t0

        # 4 线程 × 3 次 = 12 calls × 0.05s = 0.55s
        self.assertEqual(call_count, 12)
        # 至少 0.5s（实际会更多）
        self.assertGreaterEqual(elapsed, 0.5)


class TestPublicThrottleHelpers(unittest.TestCase):
    """coingecko_throttle / binance_throttle 等公共 API。"""

    def setUp(self):
        from core.rate_limiter import reset_for_tests
        reset_for_tests()

    def test_coingecko_interval_is_9_per_min(self):
        """CoinGecko ~9 calls/min (6.5s 间隔)"""
        from core.rate_limiter import _LIMITERS
        self.assertEqual(_LIMITERS["coingecko"].min_interval, 6.5)

    def test_binance_interval_is_600_per_min(self):
        """Binance 600 calls/min (0.1s 间隔)"""
        from core.rate_limiter import _LIMITERS
        self.assertEqual(_LIMITERS["binance"].min_interval, 0.10)

    def test_all_throttle_helpers_callable(self):
        """5 个公共 throttle 都能调"""
        from core.rate_limiter import (
            coingecko_throttle, binance_throttle, stooq_throttle,
            frankfurter_throttle, google_throttle,
        )
        # 全部首次调用不抛异常
        coingecko_throttle()
        binance_throttle()
        stooq_throttle()
        frankfurter_throttle()
        google_throttle()


class TestPriceClientThrottleIntegration(unittest.TestCase):
    """price_client 调用 fetch 路径会触发 throttle（不抛异常）。"""

    def setUp(self):
        from core.rate_limiter import reset_for_tests
        reset_for_tests()

    def test_binance_throttle_does_not_block_first_call(self):
        """首次 Binance 调用不阻塞"""
        from core.rate_limiter import binance_throttle
        t0 = time.monotonic()
        binance_throttle()
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.05)

    def test_coingecko_throttle_waits_6_5s(self):
        """连续两次 coingecko_throttle 至少等 6.5s"""
        from core.rate_limiter import coingecko_throttle
        coingecko_throttle()  # 首次立即
        t0 = time.monotonic()
        coingecko_throttle()  # 第二次应 wait
        elapsed = time.monotonic() - t0
        # 应该 ≥ 6s
        self.assertGreaterEqual(elapsed, 6.0)


if __name__ == "__main__":
    unittest.main()
