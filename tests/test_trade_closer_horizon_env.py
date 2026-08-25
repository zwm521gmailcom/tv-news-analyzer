"""
Tests for environment variable override of PROFIT_LOCK_BY_HORIZON / STOP_LOSS_BY_HORIZON
(config.settings, v1.2.2+).

覆盖两个层面：

A. 子进程隔离测试
   - config.settings 模块级常量只读 env 一次，必须用 subprocess 才能测不同 env 配置
   - 验证：每个 PROFIT_LOCK_* / STOP_LOSS_* 都能被对应 env 覆盖
   - 验证：未设 env 时走默认 (15/20/40/60 与 -8/-12/-15/-25)
   - 验证：部分覆盖只影响对应 horizon，其他保持默认

B. _horizon_thresholds 走 settings（不 mock）
   - 直接 import 验证 _horizon_thresholds 每次调用都读 settings（动态）
   - 验证未知 horizon fallback

不修改 settings.py 代码本身；不引入新依赖。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

# 让 tests/ 能找到顶层包（用于 Part B 直接 import）
_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _PROJECT_ROOT)


# ── Part A: 子进程隔离工具 ──────────────────────────────────

# 子进程跑的代码模板：导入 settings 并把所有 horizon 阈值打印为 JSON。
# 关键点：load_dotenv() 只覆盖"未设置"的 env，所以子进程 env 中的 override
# 会优先于 .env 文件的值。运行前先清空会污染默认值的 env 变量，确保 "default"
# 测试场景干净。
_SUBPROCESS_BODY = """
import json
import sys

# 父进程已经清理 + 应用了 env 变量（见 _run_with_env），这里不要 pop，
# 否则会把 override 干掉。注意 load_dotenv() 默认不覆盖已存在的 env。
sys.path.insert(0, '.')
from config import settings  # noqa: E402

out = {
    "profit_lock_daily":   settings.PROFIT_LOCK_BY_HORIZON.get("daily"),
    "profit_lock_3day":    settings.PROFIT_LOCK_BY_HORIZON.get("3day"),
    "profit_lock_weekly":  settings.PROFIT_LOCK_BY_HORIZON.get("weekly"),
    "profit_lock_monthly": settings.PROFIT_LOCK_BY_HORIZON.get("monthly"),
    "stop_loss_daily":     settings.STOP_LOSS_BY_HORIZON.get("daily"),
    "stop_loss_3day":      settings.STOP_LOSS_BY_HORIZON.get("3day"),
    "stop_loss_weekly":    settings.STOP_LOSS_BY_HORIZON.get("weekly"),
    "stop_loss_monthly":   settings.STOP_LOSS_BY_HORIZON.get("monthly"),
}
print("__RESULT_JSON__" + json.dumps(out) + "__END__")
"""


def _run_with_env(env: dict[str, str]) -> dict:
    """Run the snapshot snippet in a fresh subprocess with the given env override.

    Returns parsed JSON dict with all 8 horizon thresholds.
    Raises RuntimeError if subprocess fails.
    """
    full_env = os.environ.copy()
    # 清空会让 "default" 测试不可信的 env 变量
    for k in (
        "PROFIT_LOCK_DAILY", "PROFIT_LOCK_3DAY", "PROFIT_LOCK_WEEKLY", "PROFIT_LOCK_MONTHLY",
        "STOP_LOSS_DAILY", "STOP_LOSS_3DAY", "STOP_LOSS_WEEKLY", "STOP_LOSS_MONTHLY",
    ):
        full_env.pop(k, None)
    # 应用 override
    full_env.update(env)

    proc = subprocess.run(
        [sys.executable, "-c", _SUBPROCESS_BODY],
        cwd=_PROJECT_ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"subprocess failed (rc={proc.returncode}):\n"
            f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
        )
    # 解析带 sentinel 的 JSON 输出
    out = proc.stdout
    start = out.find("__RESULT_JSON__")
    end = out.find("__END__")
    if start == -1 or end == -1:
        raise RuntimeError(f"subprocess output malformed:\n{out}\nstderr:\n{proc.stderr}")
    payload = out[start + len("__RESULT_JSON__"):end]
    return json.loads(payload)


# ── Part A: 子进程 env override 测试 ───────────────────────


class EnvOverrideDefaultsTest(unittest.TestCase):
    """不设任何 env 时，settings 走硬编码默认"""

    def test_defaults_when_no_env(self):
        r = _run_with_env({})
        # 期望: 15 / 20 / 40 / 60, -8 / -12 / -15 / -25
        self.assertEqual(r["profit_lock_daily"], 15.0)
        self.assertEqual(r["profit_lock_3day"], 20.0)
        self.assertEqual(r["profit_lock_weekly"], 40.0)
        self.assertEqual(r["profit_lock_monthly"], 60.0)
        self.assertEqual(r["stop_loss_daily"], -8.0)
        self.assertEqual(r["stop_loss_3day"], -12.0)
        self.assertEqual(r["stop_loss_weekly"], -15.0)
        self.assertEqual(r["stop_loss_monthly"], -25.0)


class EnvOverrideSingleTest(unittest.TestCase):
    """单独覆盖某一个 horizon"""

    def test_override_profit_lock_weekly(self):
        r = _run_with_env({"PROFIT_LOCK_WEEKLY": "55"})
        self.assertEqual(r["profit_lock_weekly"], 55.0)

    def test_override_profit_lock_daily(self):
        r = _run_with_env({"PROFIT_LOCK_DAILY": "25"})
        self.assertEqual(r["profit_lock_daily"], 25.0)

    def test_override_profit_lock_3day(self):
        r = _run_with_env({"PROFIT_LOCK_3DAY": "30"})
        self.assertEqual(r["profit_lock_3day"], 30.0)

    def test_override_profit_lock_monthly(self):
        r = _run_with_env({"PROFIT_LOCK_MONTHLY": "75"})
        self.assertEqual(r["profit_lock_monthly"], 75.0)

    def test_override_stop_loss_weekly(self):
        r = _run_with_env({"STOP_LOSS_WEEKLY": "-20"})
        self.assertEqual(r["stop_loss_weekly"], -20.0)

    def test_override_stop_loss_daily(self):
        r = _run_with_env({"STOP_LOSS_DAILY": "-5"})
        self.assertEqual(r["stop_loss_daily"], -5.0)

    def test_override_stop_loss_3day(self):
        r = _run_with_env({"STOP_LOSS_3DAY": "-10"})
        self.assertEqual(r["stop_loss_3day"], -10.0)

    def test_override_stop_loss_monthly(self):
        r = _run_with_env({"STOP_LOSS_MONTHLY": "-30"})
        self.assertEqual(r["stop_loss_monthly"], -30.0)


class EnvOverrideMultipleTest(unittest.TestCase):
    """同时覆盖多个 horizon"""

    def test_override_all_profit_locks(self):
        r = _run_with_env({
            "PROFIT_LOCK_DAILY": "20",
            "PROFIT_LOCK_3DAY": "30",
            "PROFIT_LOCK_WEEKLY": "50",
            "PROFIT_LOCK_MONTHLY": "70",
        })
        self.assertEqual(r["profit_lock_daily"], 20.0)
        self.assertEqual(r["profit_lock_3day"], 30.0)
        self.assertEqual(r["profit_lock_weekly"], 50.0)
        self.assertEqual(r["profit_lock_monthly"], 70.0)
        # stop_loss 未覆盖 → 默认
        self.assertEqual(r["stop_loss_daily"], -8.0)
        self.assertEqual(r["stop_loss_weekly"], -15.0)

    def test_override_mixed_profit_and_stop(self):
        r = _run_with_env({
            "PROFIT_LOCK_DAILY": "20",
            "STOP_LOSS_DAILY": "-10",
            "PROFIT_LOCK_WEEKLY": "50",
            "STOP_LOSS_WEEKLY": "-20",
        })
        self.assertEqual(r["profit_lock_daily"], 20.0)
        self.assertEqual(r["stop_loss_daily"], -10.0)
        self.assertEqual(r["profit_lock_weekly"], 50.0)
        self.assertEqual(r["stop_loss_weekly"], -20.0)
        # 未覆盖 → 默认
        self.assertEqual(r["profit_lock_3day"], 20.0)
        self.assertEqual(r["profit_lock_monthly"], 60.0)
        self.assertEqual(r["stop_loss_3day"], -12.0)
        self.assertEqual(r["stop_loss_monthly"], -25.0)


class EnvOverridePartialTest(unittest.TestCase):
    """只覆盖一个 horizon，其他保持默认"""

    def test_partial_override_only_one_horizon(self):
        r = _run_with_env({"PROFIT_LOCK_3DAY": "30"})
        self.assertEqual(r["profit_lock_3day"], 30.0)
        # 其他 profit_lock 保持默认
        self.assertEqual(r["profit_lock_weekly"], 40.0)
        self.assertEqual(r["profit_lock_daily"], 15.0)
        self.assertEqual(r["profit_lock_monthly"], 60.0)
        # 所有 stop_loss 保持默认
        self.assertEqual(r["stop_loss_3day"], -12.0)
        self.assertEqual(r["stop_loss_weekly"], -15.0)
        self.assertEqual(r["stop_loss_daily"], -8.0)
        self.assertEqual(r["stop_loss_monthly"], -25.0)


class EnvOverrideParsingTest(unittest.TestCase):
    """env 解析的边界情况"""

    def test_negative_threshold_parsing(self):
        """负数（止损）应正确解析"""
        r = _run_with_env({"STOP_LOSS_WEEKLY": "-12.5"})
        self.assertEqual(r["stop_loss_weekly"], -12.5)

    def test_float_parsing(self):
        """小数（profit_lock）应正确解析"""
        r = _run_with_env({"PROFIT_LOCK_MONTHLY": "55.7"})
        self.assertEqual(r["profit_lock_monthly"], 55.7)

    def test_zero_threshold_parsing(self):
        """0 是合法值（关闭某 horizon 锁利/止损）"""
        r = _run_with_env({"PROFIT_LOCK_DAILY": "0", "STOP_LOSS_DAILY": "0"})
        self.assertEqual(r["profit_lock_daily"], 0.0)
        self.assertEqual(r["stop_loss_daily"], 0.0)


# ── Part B: _horizon_thresholds 走 settings（直接 import）────


class HorizonThresholdsLiveTest(unittest.TestCase):
    """验证 _horizon_thresholds 用的是 settings.PROFIT_LOCK_BY_HORIZON"""

    def test_returns_values_from_settings(self):
        from config import settings
        from pipeline.trade_closer import _horizon_thresholds

        pl, sl = _horizon_thresholds("weekly")
        self.assertEqual(pl, settings.PROFIT_LOCK_BY_HORIZON["weekly"])
        self.assertEqual(sl, settings.STOP_LOSS_BY_HORIZON["weekly"])

    def test_returns_values_for_daily_from_settings(self):
        from config import settings
        from pipeline.trade_closer import _horizon_thresholds

        pl, sl = _horizon_thresholds("daily")
        self.assertEqual(pl, settings.PROFIT_LOCK_BY_HORIZON["daily"])
        self.assertEqual(sl, settings.STOP_LOSS_BY_HORIZON["daily"])

    def test_unknown_horizon_fallback(self):
        """未知 horizon → fallback 到 (20.0, -10.0)"""
        from pipeline.trade_closer import _horizon_thresholds

        pl, sl = _horizon_thresholds("xyz_unknown")
        self.assertEqual(pl, 20.0)
        self.assertEqual(sl, -10.0)

    def test_empty_string_horizon_fallback(self):
        """空字符串 → fallback (因为 settings dict 里没有该 key)"""
        from pipeline.trade_closer import _horizon_thresholds

        pl, sl = _horizon_thresholds("")
        self.assertEqual(pl, 20.0)
        self.assertEqual(sl, -10.0)


if __name__ == "__main__":
    unittest.main()
