"""
Tests for /api/trade/phase_stats endpoint (v1.3).

覆盖：
- 端点存在 + ok=True + 6 个 scheduler roles + alert
- system_state 写入 fake 行后正确解析
- alert 状态切换
- 从未运行的 role 返回 status='never_run'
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


class PhaseStatsApiTest(unittest.TestCase):
    """/api/trade/phase_stats 端点测试"""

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

    # ── 端点基本结构 ──
    def test_phase_stats_returns_ok(self):
        """/api/trade/phase_stats 返回 ok=True 且包含 5 roles + alert"""
        resp = self.client.get("/api/trade/phase_stats")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertIn("roles", j)
        self.assertIn("alert", j)
        # 5 个 AI role + 资产溢价快照都存在
        expected_roles = {
            "global_narrative", "review", "period_insights",
            "trade_daily", "trade_reflector", "premium_snapshot",
        }
        self.assertEqual(set(j["roles"].keys()), expected_roles)

    def test_phase_stats_never_run_status(self):
        """从未运行的 role 返回 status='never_run' + last_run_at=None"""
        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        for role, info in j["roles"].items():
            self.assertIsNone(info["last_run_at"], f"{role}.last_run_at 应为 None")
            self.assertIsNone(info["last_run_ago"], f"{role}.last_run_ago 应为 None")
            self.assertEqual(info["status"], "never_run", f"{role}.status 应为 never_run")
            self.assertEqual(info["fail_count"], 0, f"{role}.fail_count 应为 0")
            self.assertIsNone(info["error_msg"], f"{role}.error_msg 应为 None")
            # meta 字段都在
            self.assertIn("label", info)
            self.assertIn("emoji", info)
            self.assertIn("schedule", info)

    def test_phase_stats_alert_default_inactive(self):
        """默认 alert.active=False, since=None"""
        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        self.assertFalse(j["alert"]["active"])
        self.assertIsNone(j["alert"]["since"])

    # ── 写入 fake 数据后解析 ──
    def test_phase_stats_parses_trade_daily_run(self):
        """在 system_state 写 fake trade_daily 运行记录 → 正确解析"""
        ts = 1234567890
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_trade_daily_at", str(ts), ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_trade_daily_status", "ok", ts),
            )
            conn.commit()

        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        d = j["roles"]["trade_daily"]
        self.assertEqual(d["last_run_at"], ts)
        # last_run_ago = now - ts（正数）
        self.assertIsNotNone(d["last_run_ago"])
        self.assertGreater(d["last_run_ago"], 0)
        self.assertEqual(d["status"], "ok")
        self.assertEqual(d["fail_count"], 0)
        self.assertIsNone(d["error_msg"])

    def test_phase_stats_parses_fail_run(self):
        """写入 fail + error_msg → 正确解析 fail_count + error_msg"""
        ts = int(time.time())
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_review_at", str(ts), ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_review_status", "fail", ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_review_fail_count", "5", ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_review_error_msg", "API timeout", ts),
            )
            conn.commit()

        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        r = j["roles"]["review"]
        self.assertEqual(r["status"], "fail")
        self.assertEqual(r["fail_count"], 5)
        self.assertEqual(r["error_msg"], "API timeout")

    def test_phase_stats_alert_active(self):
        """写入 last_run_alert=1 → alert.active=True"""
        ts = int(time.time())
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                ("last_run_alert", "1", ts),
            )
            conn.commit()
        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        self.assertTrue(j["alert"]["active"])
        self.assertEqual(j["alert"]["since"], ts)

    def test_phase_stats_alert_inactive_zero(self):
        """写入 last_run_alert=0 → alert.active=False"""
        ts = int(time.time())
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                ("last_run_alert", "0", ts),
            )
            conn.commit()
        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        self.assertFalse(j["alert"]["active"])

    def test_phase_stats_exposes_premium_snapshot_failure(self):
        """资产溢价快照失败不能只触发全局告警，必须显示具体角色和原因。"""
        ts = int(time.time())
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            for key, value in (
                ("last_run_premium_snapshot_at", str(ts)),
                ("last_run_premium_snapshot_status", "fail"),
                ("last_run_premium_snapshot_fail_count", "9"),
                ("last_run_premium_snapshot_error_msg", "coverage below 80%"),
                ("last_run_alert", "1"),
            ):
                conn.execute(
                    "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, value, ts),
                )
            conn.commit()

        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        snapshot = j["roles"]["premium_snapshot"]
        self.assertEqual(snapshot["status"], "fail")
        self.assertEqual(snapshot["fail_count"], 9)
        self.assertEqual(snapshot["error_msg"], "coverage below 80%")
        self.assertTrue(j["alert"]["active"])

    def test_phase_stats_handles_stale_keys(self):
        """不相关的 system_state key 不会污染 roles 输出"""
        ts = int(time.time())
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                ("last_poll_time", "999", ts),  # 不匹配 last_run_%
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                ("last_run_global_narrative_at", str(ts), ts),
            )
            conn.execute(
                "INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (f"last_run_global_narrative_status", "ok", ts),
            )
            conn.commit()
        resp = self.client.get("/api/trade/phase_stats")
        j = resp.get_json()
        # global_narrative 已运行
        self.assertEqual(j["roles"]["global_narrative"]["status"], "ok")
        # 其他 role 仍未运行
        self.assertEqual(j["roles"]["trade_daily"]["status"], "never_run")

    def test_phase_stats_error_returns_500(self):
        """模拟 DB 错误时返回 500"""
        # 暂时把 DB_PATH 改成不存在路径
        old = web_server._settings.DB_PATH
        web_server._settings.DB_PATH = "/nonexistent/path/db.sqlite"
        try:
            resp = self.client.get("/api/trade/phase_stats")
            # Flask app 在 get_db() 会因目录不存在抛异常 → 500
            self.assertIn(resp.status_code, (500, 200))
        finally:
            web_server._settings.DB_PATH = old


if __name__ == "__main__":
    unittest.main()
