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


class EvidenceSelectionTest(unittest.TestCase):
    """Quotas are hard constraints applied after score ordering."""

    def _rows(self):
        rows = []
        # index-heavy, top-tier; the first three are DISTINCT urgent stories
        # (near-identical headlines would legitimately cluster into one event)
        urgent_titles = [
            "Federal Reserve delivers emergency rate cut",
            "Treasury announces unexpected bond buyback program",
            "SEC halts trading in major brokerage shares",
        ]
        for i, title in enumerate(urgent_titles):
            rows.append(_news(f"urg{i}", title, 1_795_600_000 + i * 60,
                              urgency=1, symbols=["SP:SPX"],
                              body="z" * 1500, market="index"))
        for i in range(9):
            rows.append(_news(f"idx{i}", f"Regional bank earnings report {i}", 1_795_600_000 + i * 60,
                              urgency=2, symbols=["SP:SPX"],
                              body="z" * 1500, market="index"))
        # crypto from a single non-top-tier provider
        for i in range(10):
            rows.append(_news(f"cry{i}", f"Token listing event {i}", 1_795_600_000 + i * 60,
                              provider="PANews", market="crypto",
                              symbols=["BINANCE:BTCUSDT"], body="c" * 800))
        # fx and futures so market spread is achievable
        for i in range(4):
            rows.append(_news(f"fx{i}", f"Currency intervention report {i}", 1_795_600_000 + i * 60,
                              market="forex", symbols=["FX:EURUSD"], body="f" * 700))
            rows.append(_news(f"fut{i}", f"Crude inventory draw {i}", 1_795_600_000 + i * 60,
                              market="futures", symbols=["NYMEX:CL1!"], body="o" * 700))
        return rows

    def test_selection_never_exceeds_top_n(self):
        """top_n is an upper bound, not a guarantee.

        The provider ceiling is hard, so a diverse bundle may be shorter than
        requested — that is the intended trade-off, not a shortfall bug.
        """
        from pipeline.intel_events import build_events, select_evidence

        events = build_events(self._rows())
        picked = select_evidence(events, top_n=5)
        self.assertLessEqual(len(picked), 5)
        self.assertTrue(picked)
        self.assertTrue(all(e["is_selected"] for e in picked))

    def test_top_n_is_capped(self):
        from config import intel_weights
        from pipeline.intel_events import build_events, select_evidence

        events = build_events(self._rows())
        picked = select_evidence(events, top_n=10_000)
        self.assertLessEqual(len(picked), intel_weights.SELECTION_MAX_N)

    def test_market_spread_quota(self):
        from config import intel_weights
        from pipeline.intel_events import build_events, select_evidence

        events = build_events(self._rows())
        picked = select_evidence(events, top_n=12)
        markets = {m for e in picked for m in e["markets"]}
        self.assertGreaterEqual(len(markets), intel_weights.MIN_DISTINCT_MARKETS)

    def test_urgent_quota_when_available(self):
        from config import intel_weights
        from pipeline.intel_events import build_events, select_evidence

        events = build_events(self._rows())
        picked = select_evidence(events, top_n=10)
        urgent = sum(1 for e in picked if e["urgency_max"] == 1)
        self.assertGreaterEqual(urgent, intel_weights.MIN_URGENT_IF_AVAILABLE)

    def test_single_provider_share_is_capped(self):
        """A dominant outlet must not crowd out the rest.

        Needs >=3 major providers: with only two, the largest share is at least
        50%, so a 40% ceiling is arithmetically unsatisfiable.
        """
        from config import intel_weights
        from pipeline.intel_events import build_events, select_evidence

        subjects = [
            "Copper smelter outage in Chile", "Wheat export ban lifted",
            "Lithium refinery opens in Nevada", "Panama canal draft limits eased",
            "Nickel stockpiles swell in Shanghai", "Soybean crush margins widen",
            "Aluminium smelter curtails output", "Iron ore port congestion clears",
            "Zinc concentrate fees rebound", "Cobalt shipment delays reported",
            "Natural gas storage injection beats", "Uranium enrichment contract signed",
            "Palladium lease rates spike", "Tin inventories draw down",
            "Lead battery demand softens", "Silver mine permit approved",
            "Platinum autocatalyst orders rise", "Molybdenum tender awarded",
            "Manganese ore pricing settled", "Graphite anode plant commissioned",
        ]
        rows = []
        third = len(subjects) // 3
        for pi, (prov, market) in enumerate((("PANews", "crypto"), ("Reuters", "index"),
                                             ("Dow Jones Newswires", "futures"))):
            for i, subject in enumerate(subjects[pi * third:(pi + 1) * third]):
                rows.append(_news(f"{prov[:3]}{i}", subject,
                                  1_795_600_000 + i * 3600, provider=prov,
                                  market=market, body="q" * 900))
        # Distinct subjects per provider so events stay single-provider;
        # otherwise one story reported by three outlets is (correctly) one
        # event carrying all three, and a per-provider share is meaningless.
        picked = select_evidence(build_events(rows), top_n=12)
        self.assertTrue(picked)
        counts = {}
        for e in picked:
            for prov in e["providers"]:
                counts[prov] = counts.get(prov, 0) + 1
        share = max(counts.values()) / len(picked)
        self.assertLessEqual(share, intel_weights.MAX_SINGLE_PROVIDER_SHARE + 1e-9)

    def test_two_provider_pool_is_exempt_from_the_ceiling(self):
        """With two outlets the 40% ceiling cannot hold; still return evidence."""
        from pipeline.intel_events import build_events, select_evidence

        topics = ["Copper outage", "Wheat ban lifted", "Lithium plant opens",
                  "Canal limits eased", "Nickel stocks swell", "Soybean margins widen",
                  "Aluminium curtailment", "Port congestion clears", "Zinc fees rebound",
                  "Cobalt delays reported"]
        rows = [_news(f"p{i}", t, 1_795_600_000 + i * 3600,
                      provider="PANews", market="crypto", body="q" * 900)
                for i, t in enumerate(topics)]
        rows += [_news(f"r{i}", t, 1_795_600_000 + i * 3600 + 60,
                       provider="Reuters", market="index", body="m" * 900)
                 for i, t in enumerate(topics)]
        picked = select_evidence(build_events(rows), top_n=10)
        self.assertEqual(len(picked), 10)
        self.assertEqual(len({p for e in picked for p in e["providers"]}), 2)

    def test_unselected_events_are_flagged_zero(self):
        from pipeline.intel_events import build_events, select_evidence

        events = build_events(self._rows())
        picked = select_evidence(events, top_n=3)
        picked_ids = {e["event_id"] for e in picked}
        for e in events:
            self.assertEqual(bool(e["is_selected"]), e["event_id"] in picked_ids)


class BodyTruncationTest(unittest.TestCase):
    def test_long_body_keeps_head_and_tail(self):
        from config import intel_weights
        from pipeline.intel_events import truncate_body

        body = "HEAD" + ("m" * 5000) + "TAIL"
        out = truncate_body(body)
        self.assertLessEqual(len(out), intel_weights.BODY_TRUNCATE_CHARS + 32)
        self.assertTrue(out.startswith("HEAD"))
        self.assertTrue(out.endswith("TAIL"))

    def test_short_body_is_unchanged(self):
        from pipeline.intel_events import truncate_body

        self.assertEqual(truncate_body("short text"), "short text")

    def test_empty_body_is_safe(self):
        from pipeline.intel_events import truncate_body

        self.assertEqual(truncate_body(""), "")
        self.assertEqual(truncate_body(None), "")


class DataGapTest(unittest.TestCase):
    def test_fresh_evidence_is_not_stale(self):
        from pipeline.intel_events import detect_data_gap

        cutoff = 1_795_600_000
        rows = [_news("n1", "Fresh story", cutoff - 3600)]
        gap = detect_data_gap(rows, cutoff)
        self.assertFalse(gap["is_stale"])
        self.assertTrue(gap["has_news"])

    def test_old_evidence_is_stale(self):
        from pipeline.intel_events import detect_data_gap

        cutoff = 1_795_600_000
        rows = [_news("n1", "Old story", cutoff - 50 * 86400)]
        gap = detect_data_gap(rows, cutoff)
        self.assertTrue(gap["is_stale"])
        self.assertGreater(gap["gap_hours"], 24)

    def test_no_news_is_stale(self):
        from pipeline.intel_events import detect_data_gap

        gap = detect_data_gap([], 1_795_600_000)
        self.assertFalse(gap["has_news"])
        self.assertTrue(gap["is_stale"])

    def test_coverage_gaps_lists_internal_holes(self):
        """The live archive has two real holes; both must be reported."""
        from pipeline.intel_events import detect_data_gap

        day = 86400
        base = 1_795_600_000
        rows = (
            [_news(f"a{i}", "Early", base - 60 * day + i * day) for i in range(3)]
            + [_news(f"b{i}", "Middle", base - 30 * day + i * day) for i in range(3)]
            + [_news(f"c{i}", "Late", base - 2 * day + i * day) for i in range(3)]
        )
        gap = detect_data_gap(rows, base)
        holes = gap["coverage_gaps"]
        self.assertGreaterEqual(len(holes), 2)
        for hole in holes:
            self.assertGreater(hole["days"], 3)
            self.assertLess(hole["start"], hole["end"])

    def test_gap_note_forbids_current_tense_when_stale(self):
        from pipeline.intel_events import detect_data_gap

        gap = detect_data_gap([_news("n1", "Old", 1_795_600_000 - 40 * 86400)], 1_795_600_000)
        self.assertIn("historical", gap["note"].lower())


if __name__ == "__main__":
    unittest.main()