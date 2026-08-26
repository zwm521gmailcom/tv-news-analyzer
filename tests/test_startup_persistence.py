import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


class StartupPersistenceTests(unittest.TestCase):
    def test_startup_script_installs_launchd_jobs_for_persistent_services(self):
        script = (ROOT / "tvnews.sh").read_text()
        self.assertIn("launchctl bootstrap", script)
        self.assertIn("launchctl bootout", script)
        self.assertIn("install_launchd", script)
        self.assertIn("launchd_services_active", script)
        self.assertIn("falling back to screen", script)
        self.assertIn("screen -dmS", script)
        self.assertIn("resolve_python_bin", script)
        self.assertIn("/opt/homebrew/bin/python3", script)

    def test_launchd_templates_keep_web_and_news_alive(self):
        for name in ("web", "news"):
            template = (ROOT / "scripts" / "launchd" / f"com.tvnews.analyzer.{name}.plist").read_text()
            self.assertIn("__ROOT_DIR__", template)
            self.assertIn("__PYTHON_BIN__", template)
            self.assertIn("/bin/bash", template)
            self.assertIn("__ROOT_DIR__/scripts/launchd/run_service.sh", template)
            self.assertIn("<key>KeepAlive</key>", template)
            self.assertIn("<key>RunAtLoad</key>", template)

    def test_launchd_wrapper_executes_the_configured_python_from_project_root(self):
        wrapper = (ROOT / "scripts" / "launchd" / "run_service.sh").read_text()
        self.assertIn('cd "$ROOT_DIR"', wrapper)
        self.assertIn('exec "$PYTHON_BIN" -u', wrapper)


if __name__ == "__main__":
    unittest.main()
