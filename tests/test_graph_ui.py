import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class GraphUiRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "web" / "graph.html").read_text(encoding="utf-8")

    def test_graph_page_clips_hidden_detail_panel(self):
        self.assertRegex(
            self.html,
            r"html\s*\{[^}]*overflow-x\s*:\s*hidden",
            "隐藏的详情面板不应撑大页面的横向滚动区域",
        )

    def test_graph_defaults_to_recent_window(self):
        self.assertRegex(
            self.html,
            r'<option\s+value="24"\s+selected',
            "关系图默认应使用近期数据，避免首次打开加载全部历史新闻",
        )

    def test_graph_has_connected_only_control(self):
        self.assertIn('id="connectedOnly"', self.html)
        self.assertRegex(self.html, r'id="connectedOnly"[^>]*checked')
        self.assertIn("function filterGraphData", self.html)

    def test_graph_has_visible_load_error_state(self):
        self.assertIn('id="graphError"', self.html)
        self.assertIn("function showGraphError", self.html)
        self.assertIn("resp.ok", self.html)
        self.assertIn("showGraphError", self.html)

    def test_graph_validates_api_shape_before_rendering(self):
        self.assertRegex(
            self.html,
            r"Array\.isArray\(data\.nodes\).*Array\.isArray\(data\.edges\)",
        )


if __name__ == "__main__":
    unittest.main()
