import pathlib
import os
import subprocess
import sys
import tempfile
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
        self.assertIn('"$ROOT_DIR/venv/bin/python3"', script)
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

    def test_launcher_reconciles_workers_that_outlive_screen_or_pid_file(self):
        script = (ROOT / "tvnews.sh").read_text()
        self.assertIn("project_process_pids", script)
        self.assertIn("stop_project_processes", script)
        self.assertIn("running outside manager", script)

    def test_start_prefers_the_existing_screen_manager(self):
        script = (ROOT / "tvnews.sh").read_text()
        self.assertIn("existing persistent manager", script)
        self.assertIn("start_screen_all", script)

    def test_process_discovery_finds_and_stops_an_unmanaged_worker(self):
        marker = os.path.join(tempfile.gettempdir(), "tvnews-test-worker-marker.py")
        worker = subprocess.Popen([
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
            marker,
        ])
        try:
            env = os.environ.copy()
            env["TVNEWS_TEST_MARKER"] = marker
            command = (
                f'source "{ROOT / "tvnews.sh"}"; '
                'project_process_pids "$TVNEWS_TEST_MARKER"'
            )
            discovered = subprocess.run(
                ["bash", "-c", command],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.split()
            self.assertIn(str(worker.pid), discovered)

            stop_command = (
                f'source "{ROOT / "tvnews.sh"}"; '
                'STOP_TIMEOUT=2 stop_project_processes "test" "$TVNEWS_TEST_MARKER"'
            )
            subprocess.run(
                ["bash", "-c", stop_command],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            worker.wait(timeout=5)
            self.assertIsNotNone(worker.returncode)
        finally:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
