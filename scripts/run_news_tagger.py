"""
Run News Event Tagger — 增量标注新闻 (v1.2.3+ Phase 4a)

用法:
  python -m scripts.run_news_tagger                # 默认 100 条
  python -m scripts.run_news_tagger --limit 500    # 一次标 500 条
  python -m scripts.run_news_tagger --batch 5      # 每批 5 条（防 LLM 限速）

工作机制:
- LEFT JOIN news_event_tags → 找没标过 tag 的 raw_news
- 批量给 LLM
- INSERT OR IGNORE 写库（增量）
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    parser = argparse.ArgumentParser(description="增量标注新闻事件")
    parser.add_argument("--limit", type=int, default=100, help="最多标注多少条未标注新闻")
    parser.add_argument("--batch", type=int, default=10, help="每批 LLM 调用几条新闻")
    parser.add_argument("--db", type=str, default=None, help="覆盖 DB 路径")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.db:
        import config.settings as s
        s.DB_PATH = args.db

    from pipeline.news_event_tagger import run_tagger
    result = asyncio.run(run_tagger(limit=args.limit, batch_size=args.batch))
    print()
    print("=" * 60)
    print("News Event Tagger 结果")
    print("=" * 60)
    print(f"  considered: {result.get('considered', 0)}")
    print(f"  tagged: {result.get('tagged', 0)}")
    print(f"  skipped: {result.get('skipped', 0)}")
    if result.get('msg'):
        print(f"  msg: {result['msg']}")


if __name__ == "__main__":
    main()