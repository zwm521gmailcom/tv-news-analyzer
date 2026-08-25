"""
Tests for horizon-aware 止盈/止损参数 (v1.2.2+).

覆盖:
- pipeline.trade_closer._horizon_thresholds 4 horizon + unknown fallback
- pipeline.trade_closer._should_force_close 各种 horizon × pnl_pct 组合

不依赖网络；只测纯函数。
"""
import os
import sys
import unittest


# 让 tests/ 能 import 顶层包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class HorizonThresholdsTest(unittest.TestCase):
    """_horizon_thresholds 返回值随 horizon 变化"""

    def test_daily_thresholds(self):
        from pipeline.trade_closer import _horizon_thresholds
        profit_lock, stop_loss = _horizon_thresholds("daily")
        self.assertEqual(profit_lock, 15.0)
        self.assertEqual(stop_loss, -8.0)

    def test_weekly_thresholds(self):
        from pipeline.trade_closer import _horizon_thresholds
        profit_lock, stop_loss = _horizon_thresholds("weekly")
        self.assertEqual(profit_lock, 40.0)
        self.assertEqual(stop_loss, -15.0)

    def test_monthly_thresholds(self):
        from pipeline.trade_closer import _horizon_thresholds
        profit_lock, stop_loss = _horizon_thresholds("monthly")
        self.assertEqual(profit_lock, 60.0)
        self.assertEqual(stop_loss, -25.0)

    def test_unknown_fallback(self):
        from pipeline.trade_closer import _horizon_thresholds
        profit_lock, stop_loss = _horizon_thresholds("unknown_horizon")
        self.assertEqual(profit_lock, 20.0)
        self.assertEqual(stop_loss, -10.0)


class ShouldForceCloseHorizonTest(unittest.TestCase):
    """_should_force_close 触发条件随 horizon 变化"""

    def _today(self) -> str:
        """用 pipeline/trade_closer._now_date() 保持一致的时区 (UTC+8)"""
        from pipeline.trade_closer import _now_date
        return _now_date()

    def _make_position(self, horizon: str, pnl_pct: float, entry_date: str = None) -> dict:
        """构造一个 long position dict。pnl_pct 通过 entry_price/current_price 推算。"""
        if entry_date is None:
            entry_date = self._today()
        entry_price = 100.0
        current_price = entry_price * (1.0 + pnl_pct / 100.0)
        return {
            "id": 1,
            "ticker": "TEST",
            "direction": "long",
            "entry_price": entry_price,
            "entry_date": entry_date,
            "horizon": horizon,
        }

    def test_weekly_profit_lock_trigger_at_45pct(self):
        """weekly + pnl_pct=45% → 触发锁利（weekly 阈值 40%）"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("weekly", 45.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 1.45)
        self.assertTrue(force)
        self.assertIn("weekly", reason)
        self.assertIn("锁利", reason)

    def test_weekly_no_trigger_at_25pct(self):
        """weekly + pnl_pct=25% → 不触发（没到 40% 锁利也没到 -15% 止损）"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("weekly", 25.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 1.25)
        self.assertFalse(force)
        self.assertEqual(reason, "")

    def test_daily_profit_lock_trigger_at_20pct(self):
        """daily + pnl_pct=20% → 触发锁利（daily 阈值 15%）
        注: spec 写 pnl_pct=10%, 但 10% < 15% daily 锁利阈值, 不会触发;
        因此改用 20% 才能真正验证 daily 锁利逻辑。"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("daily", 20.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 1.20)
        self.assertTrue(force)
        self.assertIn("daily", reason)
        self.assertIn("锁利", reason)

    def test_daily_no_trigger_at_10pct(self):
        """daily + pnl_pct=10% → 不触发（没到 15% 锁利也没到 -8% 止损）"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("daily", 10.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 1.10)
        self.assertFalse(force)
        self.assertEqual(reason, "")

    def test_monthly_stop_loss_trigger(self):
        """monthly + pnl_pct=-30% → 触发止损（monthly 阈值 -25%）
        注: spec 写 pnl_pct=-20%, 但 -20% > -25% (即亏损比阈值小), 不会触发;
        改用 -30% 才能真正验证 monthly 止损逻辑。"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("monthly", -30.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 0.70)
        self.assertTrue(force)
        self.assertIn("monthly", reason)
        self.assertIn("止损", reason)

    def test_monthly_no_trigger_at_minus10pct(self):
        """monthly + pnl_pct=-10% → 不触发（没到 -25% 止损也没到 60% 锁利）"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("monthly", -10.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 0.90)
        self.assertFalse(force)
        self.assertEqual(reason, "")

    def test_weekly_no_trigger_at_10pct(self):
        """weekly + pnl_pct=10% → 不触发（没到 40% 锁利也没到 -15% 止损）"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("weekly", 10.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 1.10)
        self.assertFalse(force)
        self.assertEqual(reason, "")

    def test_monthly_expired_holding_days(self):
        """monthly + days=30 → 持仓到期触发（HORIZON_DAYS["monthly"]=30）"""
        from pipeline.trade_closer import _should_force_close, HORIZON_DAYS
        # 计算 30 天前的日期 (today - 30 天)
        from datetime import datetime, timedelta
        today_str = self._today()
        d = datetime.strptime(today_str, "%Y-%m-%d")
        entry_30d_ago = (d - timedelta(days=HORIZON_DAYS["monthly"])).strftime("%Y-%m-%d")
        pos = self._make_position("monthly", 0.0, entry_date=entry_30d_ago)
        force, reason = _should_force_close(pos, pos["entry_price"])
        self.assertTrue(force)
        self.assertIn("monthly", reason)
        self.assertIn("30d", reason)

    def test_reason_contains_horizon_name_for_lock(self):
        """weekly + pnl_pct=45% → reason 同时含 'weekly' 与 '锁利'"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("weekly", 45.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 1.45)
        self.assertTrue(force)
        self.assertTrue(
            "weekly锁利" in reason or ("weekly" in reason and "锁利" in reason),
            f"reason 应包含 'weekly' 与 '锁利', got: {reason!r}",
        )

    def test_reason_contains_horizon_name_for_loss(self):
        """monthly + pnl_pct=-30% → reason 含 'monthly' 与 '止损'"""
        from pipeline.trade_closer import _should_force_close
        pos = self._make_position("monthly", -30.0, entry_date=self._today())
        force, reason = _should_force_close(pos, pos["entry_price"] * 0.70)
        self.assertTrue(force)
        self.assertIn("monthly", reason)
        self.assertIn("止损", reason)


if __name__ == "__main__":
    unittest.main()