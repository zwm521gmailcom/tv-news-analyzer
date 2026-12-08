#!/usr/bin/env python3
"""生成 README 用的全页面截图。

用法：
    venv/bin/python3 scripts/capture_screenshots.py [--only topics,intel]

要求本地服务已运行。依赖：
    venv/bin/pip install playwright
    venv/bin/python3 -m playwright install chromium
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "docs", "screenshots")
BASE = "http://127.0.0.1:5888"

PAGES = [
    ("01-dashboard.png", "/", "#news-list, .news-card, #content"),
    ("02-analytics.png", "/analytics", "#content, canvas, .panel"),
    ("03-topics.png", "/topics", "#grid .card, #digest-list"),
    ("04-intel.png", "/intel", ".thread, #content"),
    ("05-calendar.png", "/calendar", ".day-group, #content"),
    ("06-system.png", "/system", "#intelAutoGrid, .system-section"),
    ("07-backup.png", "/backup", "#content, table"),
    ("08-config.png", "/config/backfill", "#content, .panel"),
]

VIEWPORT = {"width": 1440, "height": 900}
SETTLE_MS = 2500
MAX_WAIT_MS = 20000


def capture(only: set[str] | None = None) -> int:
    from playwright.sync_api import sync_playwright

    os.makedirs(OUT_DIR, exist_ok=True)
    made, failed = 0, []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport=VIEWPORT, locale="zh-CN",
                                      timezone_id="Asia/Shanghai")
        page = context.new_page()

        for name, path, selector in PAGES:
            slug = name.split("-", 1)[1].rsplit(".", 1)[0]
            if only and slug not in only:
                continue
            url = BASE + path
            print(f"→ {name:20} {url}", end=" … ", flush=True)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=MAX_WAIT_MS)
                try:
                    page.wait_for_selector(selector, timeout=MAX_WAIT_MS)
                except Exception:
                    pass
                page.wait_for_timeout(SETTLE_MS)
                out = os.path.join(OUT_DIR, name)
                page.screenshot(path=out, full_page=True)
                print(f"ok ({os.path.getsize(out)//1024} KB)")
                made += 1
            except Exception as exc:
                print(f"FAILED: {type(exc).__name__}: {exc}")
                failed.append((name, str(exc)))

        context.close()
        browser.close()

    print(f"\n生成 {made} 张，失败 {len(failed)} 张")
    return 0 if not failed else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="只截指定页面，如 topics,intel")
    args = ap.parse_args()
    only = {s.strip() for s in args.only.split(",")} if args.only else None
    return capture(only)


if __name__ == "__main__":
    sys.exit(main())
