"""测试 /trade 页 Decisions tab 的新闻详情模态框功能。

覆盖：
  - /api/news_detail?id=<存在id> 返回正确数据（已有测试覆盖，确认）
  - /api/news_detail?id=<不存在id> 返回 404
  - 前端 DOM 结构（trade.html 包含 id="newsModal" 和 id="newsModalClose"）
  - trade.js 包含 openNewsModal 和 closeNewsModal 函数定义
"""

import os
import re
import sqlite3
import tempfile
import unittest
import asyncio
import json
import shutil

from db.database import init_db
import web.server as web_server


# ── 测试用辅助常量 ────────────────────────────────────────
# 静态文件目录（trade.html / trade.js 在这里）
WEB_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "web",
)
TRADE_HTML_PATH = os.path.join(WEB_DIR, "trade.html")
TRADE_JS_PATH = os.path.join(WEB_DIR, "trade.js")


class NewsModalApiTest(unittest.TestCase):
    """新闻详情 API 测试（含 404 路径）。"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old_db_path = web_server._settings.DB_PATH
        self._old_cookie_path = web_server._settings.COOKIE_PATH
        web_server._settings.DB_PATH = self.db_path

        self.cookie_dir = tempfile.mkdtemp(prefix="tvnews-cookies-")
        web_server._settings.COOKIE_PATH = os.path.join(self.cookie_dir, "cookies.json")
        with open(os.path.join(self.cookie_dir, "cookies.txt"), "w", encoding="utf-8") as f:
            f.write("")
        with open(web_server._settings.COOKIE_PATH, "w", encoding="utf-8") as f:
            json.dump({"cookies": {"sessionid": "cached-cookie"}}, f)

        asyncio.run(init_db())

        # 插入一条新闻（id="news-modal-test-1"）
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            INSERT INTO raw_news (
                id, title, short_desc, urgency, provider, published,
                symbols, story_body, is_flash, lang, market, fetched_at, raw_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "news-modal-test-1",
                "Modal test title",
                "Modal test summary",
                3,
                "test-provider",
                1777000100,
                '["AAPL","TSLA"]',
                "Modal test body content",
                0,
                "en",
                "us",
                1777000100,
                '{"link":"https://example.com/modal-test","storyPath":"/news/news-modal-test-1/"}',
            ),
        )
        conn.commit()
        conn.close()

        web_server.app.config["TESTING"] = True
        self.client = web_server.app.test_client()

    def tearDown(self):
        web_server._settings.DB_PATH = self._old_db_path
        web_server._settings.COOKIE_PATH = self._old_cookie_path
        shutil.rmtree(self.cookie_dir, ignore_errors=True)
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_news_detail_existing_id(self):
        """存在 id：返回 200 + 完整字段。"""
        resp = self.client.get("/api/news_detail?id=news-modal-test-1")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["title"], "Modal test title")
        self.assertEqual(data["short_desc"], "Modal test summary")
        self.assertEqual(data["story_body"], "Modal test body content")
        self.assertEqual(data["urgency"], 3)
        self.assertEqual(data["lang"], "en")
        self.assertEqual(data["market"], "us")
        self.assertEqual(data["provider"], "test-provider")
        self.assertEqual(data["symbols"], ["AAPL", "TSLA"])
        self.assertEqual(data["link"], "https://example.com/modal-test")

    def test_news_detail_missing_id_404(self):
        """不存在的 id：返回 404 + error 字段。"""
        resp = self.client.get("/api/news_detail?id=news-does-not-exist-9999")
        self.assertEqual(resp.status_code, 404)
        data = resp.get_json()
        self.assertIn("error", data)
        self.assertEqual(data["error"], "not found")

    def test_news_detail_empty_id_400(self):
        """空 id：返回 400。"""
        resp = self.client.get("/api/news_detail?id=")
        self.assertEqual(resp.status_code, 400)
        data = resp.get_json()
        self.assertIn("error", data)


class NewsModalFrontendTest(unittest.TestCase):
    """前端 DOM + JS 函数定义静态检查。"""

    def test_trade_html_has_news_modal(self):
        """trade.html 包含 id="newsModal" 元素。"""
        with open(TRADE_HTML_PATH, encoding="utf-8") as f:
            html = f.read()
        # newsModal 容器
        self.assertRegex(html, r'id=["\']newsModal["\']')
        # newsModalContent 内部容器
        self.assertRegex(html, r'id=["\']newsModalContent["\']')
        # 关闭按钮
        self.assertRegex(html, r'id=["\']newsModalClose["\']')
        # 内容容器
        self.assertRegex(html, r'id=["\']newsModalBody["\']')
        # 标题文案
        self.assertIn("📰 新闻详情", html)
        # z-index 3000（高于其他浮层）
        self.assertIn("z-index:3000", html)

    def test_trade_html_modal_before_body_close(self):
        """模态框放在 </body> 之前。"""
        with open(TRADE_HTML_PATH, encoding="utf-8") as f:
            html = f.read()
        modal_pos = html.find('id="newsModal"')
        body_close_pos = html.rfind("</body>")
        self.assertGreater(modal_pos, 0)
        self.assertGreater(body_close_pos, modal_pos)

    def test_trade_js_defines_open_close_modal(self):
        """trade.js 必须包含 openNewsModal 和 closeNewsModal 函数定义。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        # 函数定义（async 可选）
        self.assertRegex(js, r'function\s+openNewsModal\s*\(')
        self.assertRegex(js, r'function\s+closeNewsModal\s*\(')

    def test_trade_js_binds_news_modal_close(self):
        """trade.js 必须绑定 newsModalClose 按钮和背景点击事件。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("newsModalClose", js)
        # 背景点击关闭
        self.assertIn('e.target.id === \'newsModal\'', js)

    def test_trade_js_uses_news_detail_endpoint(self):
        """trade.js 必须调用 /api/news_detail 端点。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("/api/news_detail", js)
        # 必须用 encodeURIComponent 防止特殊字符
        self.assertIn("encodeURIComponent", js)

    def test_trade_js_chip_renders_data_news_id(self):
        """renderDecisionRow 渲染的可点击 chip 必须带 data-news-id 属性。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("data-news-id", js)
        # 必须用 escapeHtml 防止 XSS（chip 文本）
        # 找到 supporting_news_ids.map 所在的那行，确保 data-news-id 使用 escapeHtml
        chip_pattern = re.compile(
            r'data-news-id="\$\{escapeHtml\(nid\)\}"'
        )
        self.assertRegex(js, chip_pattern)

    def test_trade_js_chip_queryselector_binding(self):
        """loadDecisions 必须用 querySelectorAll('[data-news-id]') 绑定 click。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("[data-news-id]", js)
        self.assertIn("openNewsModal", js)
        self.assertIn("addEventListener('click'", js)


class NewsModalXssSafetyTest(unittest.TestCase):
    """XSS 安全：chip 渲染和模态框内容必须全部 escape。"""

    def test_chip_uses_escapehtml(self):
        """chip 文本必须经过 escapeHtml（防止 news id 含恶意字符）。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        # data-news-id="${escapeHtml(nid)}"
        self.assertRegex(js, r'data-news-id="\$\{escapeHtml\(nid\)\}"')
        # #${escapeHtml(nid)}
        self.assertIn("#${escapeHtml(nid)}", js)

    def test_modal_body_escapes_all_user_fields(self):
        """模态框所有 user-data 字段都用 escapeHtml。"""
        with open(TRADE_JS_PATH, encoding="utf-8") as f:
            js = f.read()
        # 关键 user-data 字段都用 escapeHtml
        for field in ("j.title", "j.lang", "j.market", "j.provider", "j.short_desc", "j.story_body", "j.link"):
            self.assertIn(f"escapeHtml({field}", js, f"字段 {field} 未 escape")
        # symbols 数组也必须 escape
        self.assertIn("j.symbols.map(escapeHtml)", js)


if __name__ == "__main__":
    unittest.main()