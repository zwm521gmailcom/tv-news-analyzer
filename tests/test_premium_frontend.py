"""
Tests for premium frontend (v1.2.3+ Phase 3)

覆盖:
- /premium 页面渲染 (200 + HTML 内容)
- /api/premium/* 端点已被 Phase 2 测试覆盖
- HTML 包含必要的 DOM 结构
- premium.js 函数定义存在
- i18n premium.* 键都齐全
"""
import os
import sys
import re
import shutil
import subprocess
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class PremiumPageTest(unittest.TestCase):
    """/premium HTML 页面"""

    def test_premium_page_returns_200(self):
        import web.server as srv
        srv.app.config["TESTING"] = True
        client = srv.app.test_client()
        r = client.get("/premium")
        self.assertEqual(r.status_code, 200)

    def test_premium_page_has_key_dom(self):
        """关键 DOM 元素存在（v1.2.3+: category heatmap 取代 tabs）"""
        import web.server as srv
        srv.app.config["TESTING"] = True
        client = srv.app.test_client()
        html = client.get("/premium").data.decode("utf-8")
        # Summary cards
        for elem_id in ("totalCount", "overvaluedCount", "undervaluedCount", "avgPremium"):
            self.assertIn(f'id="{elem_id}"', html, f"missing #{elem_id}")
        # Top 5 lists are intentionally removed; summary cards drive the detail table.
        self.assertNotIn('id="topOvervaluedList"', html)
        self.assertNotIn('id="topUndervaluedList"', html)
        self.assertNotIn('class="top5-section"', html)
        for filter_name in ("all", "overvalued", "undervalued"):
            self.assertIn(f'data-summary-filter="{filter_name}"', html)
        # Snapshot stamp
        self.assertIn('id="snapshotStamp"', html)
        # v1.2.3+: Category Heatmap（取代 4 个 tab）
        self.assertIn('id="categoryHeatmap"', html)
        self.assertIn('class="category-heatmap"', html)
        self.assertIn('id="countryFilter"', html)
        self.assertIn('id="countryFilterCount"', html)
        self.assertIn('data-i18n="premium.col.name_zh"', html)
        self.assertIn('data-i18n="premium.col.ma365"', html)
        self.assertNotIn('data-i18n="premium.col.detail"', html,
                         "row click already opens detail; trailing arrow column is redundant")
        # Selected category ticker list (默认隐藏)
        self.assertIn('id="selectedCategorySection"', html)
        self.assertIn('id="selectedCategoryTitle"', html)
        self.assertIn('id="listBody-category"', html)
        self.assertIn('id="allAssetsSection"', html)
        self.assertIn('style="display:none;"', html,
                      "the detail table should stay collapsed until a category card is clicked")
        self.assertNotIn('id="assetViewMode"', html,
                         "core assets should be selected from the category cards")
        self.assertIn('id="allAssetsTitle"', html)
        self.assertIn('id="listBody-all"', html)
        # Modal
        self.assertIn('id="detailModal"', html)
        self.assertIn('id="modalClose"', html)
        self.assertIn('id="modalBody"', html)
        self.assertIn('id="modalTicker"', html)
        # Premium.js loaded
        self.assertIn('src="/static/premium.js"', html)


class PremiumCssTest(unittest.TestCase):
    """premium.html CSS 含签名元素 pointer"""

    def test_pointer_css_present(self):
        import web.server as srv
        srv.app.config["TESTING"] = True
        client = srv.app.test_client()
        html = client.get("/premium").data.decode("utf-8")
        # 溢价指针整列已移除，避免占用表格宽度并造成视觉噪音。
        for cls in (".pointer", ".pointer-marker", ".pointer-wrap"):
            self.assertNotIn(cls, html, f"obsolete pointer CSS remains: {cls}")
        self.assertNotIn('data-i18n="premium.col.pointer"', html)
        self.assertNotIn("溢价指针", html)
        self.assertNotIn(".pointer-label", html, "pointer range labels are redundant in the table")
        self.assertIn(".list-head .num", html, "numeric table headers should align with row values")
        self.assertIn(".list-head > div, .list-row > div", html,
                      "table cells need shared padding so adjacent headers do not touch")
        self.assertIn("minmax(180px", html, "Chinese name column should have the largest flexible track")
        self.assertIn("position: sticky", html, "550-row table should keep its header visible")
        self.assertIn(".data-quality { display: block", html,
                      "data-quality labels should sit below names, not collide with them")


class PremiumJsTest(unittest.TestCase):
    """premium.js 函数完整性"""

    def test_js_has_required_functions(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "premium.js")) as f:
            js = f.read()
        for fn in ("loadSummary", "loadCategory", "renderListRow",
                   "openDetailModal", "renderSparkline", "fmtPct", "fmtMoney"):
            self.assertIn(f"function {fn}", js, f"missing function {fn}")
        self.assertIn("bindSummaryCards", js)
        self.assertIn("loadSummaryDetails", js)
        self.assertIn("summaryFilter", js)
        self.assertIn("activeCountry", js)
        self.assertIn("loadCountryOptions", js)
        self.assertIn("/api/premium/countries", js)
        self.assertIn("country=", js)
        self.assertIn("effective_premium_pct", js)
        self.assertIn("name_zh", js)
        self.assertIn("ma_365", js)
        self.assertIn("premium_pct_ma365", js)
        self.assertIn("r.premium_pct", js, "Top 5 rows must render the API premium_pct field")
        self.assertIn("category=all&limit=all", js, "default asset view must request the complete list")
        self.assertIn("core", js, "core assets must be a filter, not a hidden universe")
        self.assertIn("core_assets", js, "core assets must be a category card")
        self.assertNotIn("assetViewMode", js, "the redundant select should be removed")
        self.assertIn("renderAllAssets", js)
        self.assertNotIn("pointer-label", js, "pointer range labels should not be rendered")
        self.assertNotIn('style="text-align:right; color: var(--muted);">→</div>', js,
                         "trailing arrow column should be removed")

    def test_pointer_renderer_and_markup_are_removed(self):
        """前端不再渲染溢价指针列。"""
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "premium.js")) as f:
            js = f.read()
        self.assertNotIn("renderPointer", js)
        self.assertNotIn("pointer-marker", js)
        self.assertNotIn("pointer-wrap", js)

    def test_js_is_syntax_valid(self):
        """页面脚本必须能被浏览器解析，否则页面会一直停在 Loading。"""
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        js_path = os.path.join(os.path.dirname(__file__), "..", "web", "premium.js")
        result = subprocess.run(
            [node, "--check", js_path], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class PremiumI18nTest(unittest.TestCase):
    """i18n premium.* 键存在"""

    def test_zh_premium_keys_present(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "i18n.js")) as f:
            content = f.read()
        # 必须含 zh-Hans 段的 premium 命名空间
        zh_start = content.find("'zh-Hans':")
        en_start = content.find("'en':")
        zh_block = content[zh_start:en_start] if zh_start >= 0 and en_start >= 0 else ""
        en_block = content[en_start:en_start + 50000] if en_start >= 0 else ""
        for k in ("title", "subtitle", "note", "label", "tab", "col",
                  "top", "empty", "modal", "stamp"):
            self.assertIn(f"{k}:", zh_block, f"zh-Hans missing premium.{k}")

    def test_en_premium_keys_present(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "i18n.js")) as f:
            content = f.read()
        en_start = content.find("'en':")
        en_block = content[en_start:en_start + 50000] if en_start >= 0 else ""
        for k in ("title", "subtitle", "note", "label", "tab", "col",
                  "top", "empty", "modal", "stamp"):
            self.assertIn(f"{k}:", en_block, f"en missing premium.{k}")

    def test_nav_premium_in_both_blocks(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "i18n.js")) as f:
            content = f.read()
        self.assertIn("premium: '资产溢价'", content)
        self.assertIn("premium: 'Premium'", content)


if __name__ == "__main__":
    unittest.main()
