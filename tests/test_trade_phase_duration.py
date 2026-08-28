"""
Tests for duration_ms recording (v1.3).

覆盖：
- pipeline.scheduler._record_run 接受 duration_ms 参数并写入 system_state
- /api/trade/phase_stats 返回 duration_ms 字段
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest
import asyncio

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import init_db
import web.server as web_server
from pipeline.scheduler import _record_run


class RecordRunDurationMsTest(unittest.TestCase):
    """pipeline.scheduler._record_run 接受 duration_ms 并写入 system_state"""

    def setUp(self):
        from config import settings as _settings
        from db import database as _dbmod

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        # 通过临时改 settings.DB_PATH 跑 init_db，建表后再切回
        self._old_settings_db = _settings.DB_PATH
        _settings.DB_PATH = self.db_path
        asyncio.run(_dbmod.init_db())
        _settings.DB_PATH = self._old_settings_db
        # 让 _record_run 通过 core.risk_guard._db_path() 命中这个临时 db
        from core import risk_guard
        self._orig_db_path = risk_guard._db_path
        risk_guard._db_path = lambda *a, **kw: self.db_path

    def tearDown(self):
        from core import risk_guard
        risk_guard._db_path = self._orig_db_path
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_record_run_writes_duration_ms(self):
        """_record_run('test', 'ok', duration_ms=1234) → system_state 里 last_run_test_duration_ms='1234'"""
        _record_run("test", "ok", duration_ms=1234)
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            row = conn.execute(
                "SELECT value FROM system_state WHERE key='last_run_test_duration_ms'"
            ).fetchone()
        self.assertIsNotNone(row, "last_run_test_duration_ms 应该被写入")
        self.assertEqual(row[0], "1234")

    def test_record_run_no_duration_means_no_write(self):
        """不传 duration_ms → system_state 里没 duration_ms 行（向后兼容）"""
        _record_run("nokey", "ok")
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            row = conn.execute(
                "SELECT value FROM system_state WHERE key='last_run_nokey_duration_ms'"
            ).fetchone()
        self.assertIsNone(row, "不传 duration_ms 不应写入")

    def test_record_run_duration_on_failure(self):
        """失败时也记录 duration_ms"""
        _record_run("failkey", "fail", "boom", duration_ms=567)
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            row = conn.execute(
                "SELECT value FROM system_state WHERE key='last_run_failkey_duration_ms'"
            ).fetchone()
            status_row = conn.execute(
                "SELECT value FROM system_state WHERE key='last_run_failkey_status'"
            ).fetchone()
        self.assertEqual(row[0], "567")
        self.assertEqual(status_row[0], "fail")

    def test_record_run_backward_compat_signature(self):
        """旧调用方式 (_record_run('k', 'ok')) 仍然能用"""
        _record_run("legacy", "ok")
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            row = conn.execute(
                "SELECT value FROM system_state WHERE key='last_run_legacy_status'"
            ).fetchone()
        self.assertEqual(row[0], "ok")


class PhaseStatsDurationMsApiTest(unittest.TestCase):
    """/api/trade/phase_stats 返回 duration_ms"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old_db_path = web_server._settings.DB_PATH
        web_server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        web_server.app.config["TESTING"] = True
        self.client = web_server.app.test_client()

    def tearDown(self):
        web_server._settings.DB_PATH = self._old_db_path
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_phase_stats_returns_duration_ms(self):
        """写入 fake last_run_trade_daily_duration_ms=2500 → roles.trade_daily.duration_ms==2500"""
        ts = int(time.time())
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_trade_daily_at", str(ts), ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_trade_daily_status", "ok", ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_trade_daily_duration_ms", "2500", ts),
            )
            conn.commit()

        resp = self.client.get("/api/trade/phase_stats")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertEqual(j["roles"]["trade_daily"]["duration_ms"], 2500)

    def test_phase_stats_duration_ms_default_none(self):
        """没写 duration_ms 时 → duration_ms=None（不抛错）"""
        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        for role, info in j["roles"].items():
            self.assertIsNone(info["duration_ms"], f"{role}.duration_ms 应为 None")

    def test_phase_stats_duration_ms_for_each_role(self):
        """所有 scheduler role 都能独立记录 duration_ms"""
        ts = int(time.time())
        roles_values = {
            "global_narrative": 100,
            "review":           200,
            "period_insights":  300,
            "trade_daily":      400,
            "trade_reflector":  500,
            "premium_snapshot": 600,
        }
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            for role, val in roles_values.items():
                conn.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (f"last_run_{role}_duration_ms", str(val), ts),
                )
            conn.commit()

        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        for role, val in roles_values.items():
            self.assertEqual(
                j["roles"][role]["duration_ms"], val,
                f"{role}.duration_ms 应为 {val}",
            )


if __name__ == "__main__":
    unittest.main()
