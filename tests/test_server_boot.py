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


if __name__ == "__main__":
    unittest.main()
