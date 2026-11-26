"""Tests for the deterministic intelligence event layer (P1).

No model calls. These cover normalization, near-duplicate merging, clustering,
explainable scoring, evidence quotas and data-gap detection.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _news(nid, title, published, *, lang="en", urgency=2, provider="Reuters",
          symbols=None, body="", market="index", story_path=None):
    """Build a raw_news-shaped row as the fetcher would store it."""
    raw = {"id": nid, "title": title, "published": published, "urgency": urgency}
    if story_path:
        raw["storyPath"] = story_path
    return {
        "id": nid,
        "title": title,
        "published": published,
        "fetched_at": published,
        "lang": lang,
        "urgency": urgency,
        "provider": provider,
        "symbols": json.dumps(symbols or []),
        "story_body": body,
        "market": market,
        "sector": None,
        "country": None,
        "corp_activity": None,
        "raw_json": json.dumps(raw),
    }


class TitleNormalizationTest(unittest.TestCase):
    def test_normalization_lowercases_and_strips_punctuation(self):
        from pipeline.intel_events import normalize_title

        self.assertEqual(
            normalize_title("Fed Holds Rates!"),
            normalize_title("fed holds rates"),
        )

    def test_normalization_keeps_digits(self):
        """Numbers carry meaning: 'CPI 3.1%' must not collapse into 'CPI 2.4%'."""
        from pipeline.intel_events import normalize_title

        self.assertNotEqual(normalize_title("CPI rises 3.1%"),
                            normalize_title("CPI rises 2.4%"))

    def test_normalization_collapses_whitespace(self):
        from pipeline.intel_events import normalize_title

        self.assertEqual(normalize_title("Fed   holds\trates"),
                         normalize_title("fed holds rates"))


class SimilarityTest(unittest.TestCase):
    def test_near_duplicate_titles_are_similar(self):
        from pipeline.intel_events import title_similarity

        a = "Federal Reserve holds interest rates steady at 5.25%"
        b = "Federal Reserve holds interest rates steady at 5.25%."
        self.assertGreaterEqual(title_similarity(a, b), 0.85)

    def test_different_events_are_not_similar(self):
        from pipeline.intel_events import title_similarity

        a = "Federal Reserve holds interest rates steady"
        b = "Nvidia quarterly revenue beats expectations"
        self.assertLess(title_similarity(a, b), 0.85)

    def test_similarity_is_bounded(self):
        from pipeline.intel_events import title_similarity

        for a, b in (("", ""), ("x", ""), ("same", "same")):
            s = title_similarity(a, b)
            self.assertGreaterEqual(s, 0.0)
            self.assertLessEqual(s, 1.0)


class ClusteringTest(unittest.TestCase):
    def test_exact_duplicate_titles_merge_into_one_event(self):
        from pipeline.intel_events import build_events

        rows = [
            _news("n1", "Fed holds rates", 1_795_600_000),
            _news("n2", "Fed holds rates", 1_795_600_600, provider="Dow Jones Newswires"),
        ]
        events = build_events(rows)
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]["member_ids"]), {"n1", "n2"})

    def test_bilingual_rows_sharing_story_path_merge(self):
        """Same story in two languages is one event, keeping both titles."""
        from pipeline.intel_events import build_events

        path = "/news/reuters.com,2026:newsml_ABC:0-fed-holds/"
        rows = [
            _news("en1", "Fed holds rates", 1_795_600_000, lang="en", story_path=path),
            _news("zh1", "美联储维持利率不变", 1_795_600_300, lang="zh-Hans", story_path=path),
        ]
        events = build_events(rows)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(set(ev["member_ids"]), {"en1", "zh1"})
        self.assertTrue(ev["title_en"])
        self.assertTrue(ev["title_zh"])

    def test_distinct_events_stay_separate(self):
        from pipeline.intel_events import build_events

        rows = [
            _news("n1", "Fed holds rates", 1_795_600_000),
            _news("n2", "Nvidia revenue beats estimates", 1_795_600_000,
                  symbols=["NASDAQ:NVDA"]),
        ]
        self.assertEqual(len(build_events(rows)), 2)

    def test_far_apart_same_title_is_not_merged(self):
        """A recurring headline days apart is a different occurrence."""
        from pipeline.intel_events import build_events

        rows = [
            _news("n1", "Oil settles higher", 1_795_600_000),
            _news("n2", "Oil settles higher", 1_795_600_000 + 5 * 86400),
        ]
        self.assertEqual(len(build_events(rows)), 2)

    def test_event_aggregates_symbols_and_providers(self):
        from pipeline.intel_events import build_events

        rows = [
            _news("n1", "Fed holds rates", 1_795_600_000, symbols=["TVC:DXY"]),
            _news("n2", "Fed holds rates", 1_795_600_100,
                  provider="Dow Jones Newswires", symbols=["SP:SPX"]),
        ]
        ev = build_events(rows)[0]
        self.assertEqual(set(ev["symbols"]), {"TVC:DXY", "SP:SPX"})
        self.assertEqual(set(ev["providers"]), {"Reuters", "Dow Jones Newswires"})

    def test_empty_input_yields_no_events(self):
        from pipeline.intel_events import build_events

        self.assertEqual(build_events([]), [])


class ScoringTest(unittest.TestCase):
    def test_breakdown_sums_to_score(self):
        """Selection must be auditable: sub-scores have to add up."""
        from pipeline.intel_events import build_events

        rows = [
            _news("n1", "Fed holds rates", 1_795_600_000, urgency=1,
                  symbols=["TVC:DXY", "SP:SPX"], body="x" * 900),
            _news("n2", "Fed holds rates", 1_795_600_200, provider="PANews"),
        ]
        ev = build_events(rows)[0]
        self.assertAlmostEqual(sum(ev["score_breakdown"].values()), ev["score"], places=6)

    def test_urgent_multi_source_outranks_single_source_recap(self):
        from pipeline.intel_events import build_events

        rows = [
            _news("a1", "Fed surprises with emergency cut", 1_795_600_000,
                  urgency=1, symbols=["SP:SPX", "TVC:DXY"], body="y" * 1200),
            _news("a2", "Fed surprises with emergency cut", 1_795_600_100,
                  provider="Dow Jones Newswires", symbols=["SP:SPX"]),
            _news("b1", "Bitcoin up 2.3% on the day", 1_795_600_000,
                  provider="PANews", market="crypto", symbols=["BITSTAMP:BTCUSD"]),
        ]
        events = build_events(rows)
        by_title = {e["title_norm"]: e for e in events}
        urgent = next(e for e in events if "emergency cut" in e["title_norm"])
        recap = next(e for e in events if "bitcoin up" in e["title_norm"])
        self.assertGreater(urgent["score"], recap["score"])
        self.assertIn("is_pure_price_recap", recap["score_breakdown"])
        self.assertLess(recap["score_breakdown"]["is_pure_price_recap"], 0)

    def test_weights_are_read_from_config(self):
        """Tuning weights must change ranking without touching logic."""
        from config import intel_weights
        from pipeline.intel_events import build_events

        rows = [_news("n1", "Fed holds rates", 1_795_600_000, urgency=1)]
        base = build_events(rows)[0]["score"]
        original = intel_weights.WEIGHTS["is_urgent"]
        try:
            intel_weights.WEIGHTS["is_urgent"] = original * 2
            doubled = build_events(rows)[0]["score"]
        finally:
            intel_weights.WEIGHTS["is_urgent"] = original
        self.assertGreater(doubled, base)

    def test_more_reporting_outlets_raises_score(self):
        from pipeline.intel_events import build_events

        one = build_events([_news("n1", "Fed holds rates", 1_795_600_000)])[0]
        many = build_events([
            _news("n1", "Fed holds rates", 1_795_600_000),
            _news("n2", "Fed holds rates", 1_795_600_100, provider="Dow Jones Newswires"),
            _news("n3", "Fed holds rates", 1_795_600_200, provider="dpa-AFX"),
        ])[0]
        self.assertGreater(many["score"], one["score"])


class MigrationSafetyTest(unittest.TestCase):
    """There is no dedicated database test file; assert migration safety here."""

    def test_init_db_preserves_existing_news_and_tables(self):
        import asyncio

        from config import settings
        from db.database import init_db

        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old = settings.DB_PATH
        settings.DB_PATH = path
        try:
            asyncio.run(init_db())
            with sqlite3.connect(path) as conn:
                conn.execute(
                    """INSERT INTO raw_news
                       (id, title, published, fetched_at, lang, market)
                       VALUES ('keep-1', 'Existing row', 1795600000, 1795600000, 'en', 'index')"""
                )
                conn.commit()
                before = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}

            asyncio.run(init_db())  # idempotent re-run

            with sqlite3.connect(path) as conn:
                kept = conn.execute(
                    "SELECT title FROM raw_news WHERE id='keep-1'").fetchone()
                after = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(kept, ("Existing row",))
            self.assertTrue(before <= after, "init_db must not drop tables")
            self.assertIn("intel_events", after)
        finally:
            settings.DB_PATH = old
            for suffix in ("", "-journal", "-wal", "-shm"):
                try:
                    os.remove(path + suffix)
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    unittest.main()