"""Smoke tests for the Flask app's *boot* path.

The module-level routes are exercised by the API tests, but nothing checked
that ``web.server`` can actually start. A refactor that removed a helper used
only by the ``__main__`` block (``_free_port``) left every page 404 because the
process died on import of that branch - the suite stayed green.
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SERVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "server.py")


class ServerBootContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = open(SERVER, encoding="utf-8").read()

    def test_main_block_only_calls_defined_names(self):
        """Every helper invoked from ``__main__`` must exist in the module."""
        main = self.source.split('if __name__ == "__main__":')[-1]
        called = set(re.findall(r"\b(_[a-z][a-z0-9_]*)\s*\(", main))
        defined = set(re.findall(r"^def (_[a-z][a-z0-9_]*)\(", self.source, re.M))
        missing = sorted(called - defined)
        self.assertEqual(missing, [], f"undefined helper(s) in __main__: {missing}")

    def test_app_imports_and_serves_the_core_pages(self):
        import web.server as server

        client = server.app.test_client()
        for path in ("/", "/analytics", "/topics", "/intel", "/calendar", "/system", "/backup", "/config/backfill"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 200, path)

    def test_removed_pages_and_apis_are_gone(self):
        import web.server as server

        client = server.app.test_client()
        for path in ("/premium", "/graph", "/graph3d", "/trade", "/timeline", "/history",
                     "/api/premium/summary", "/api/premium/by_category",
                     "/api/insights/period", "/api/global_narrative", "/api/ai/jobs/latest"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404, path)


class IntelEndpointsPresentTest(unittest.TestCase):
    """Guard against endpoint loss during region-based edits.

    Rewriting the topics API once silently removed /api/intel/background because
    both lived between the same two markers.
    """

    REQUIRED = (
        "/api/topics/summary",
        "/api/topics/events",
        "/api/intel/background",
        "/api/intel/threads",
        "/api/intel/events",
        "/api/intel/review",
        "/api/intel/auto_status",
        "/api/calendar",
    )

    def test_all_intel_endpoints_declared_exactly_once(self):
        import os
        import re

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = open(os.path.join(root, "web", "server.py"), encoding="utf-8").read()
        for path in self.REQUIRED:
            count = len(re.findall(r'@app\.route\("' + re.escape(path) + r'"', src))
            self.assertEqual(count, 1, f"{path} declared {count} times")


if __name__ == "__main__":
    unittest.main()
