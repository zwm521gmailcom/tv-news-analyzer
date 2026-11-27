"""Tests for the deterministic event classification layer (T1).

The goal is coverage of the ~97% of events that never reach narrative reasoning.
Deterministic rules handle the clear majority for free; anything ambiguous is
left for the LLM layer rather than guessed.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _event(title="Fed holds rates", markets=None, symbols=None,
           providers=None, score=3.0, event_id="ev_test"):
    return {
        "event_id": event_id,
        "title_en": title,
        "title_zh": "",
        "markets": markets or ["index"],
        "symbols": symbols or [],
        "providers": providers or ["Reuters"],
        "score": score,
        "member_ids": ["n1"],
    }


class TopicVocabularyTest(unittest.TestCase):
    def test_canonical_topics_defined(self):
        from pipeline.intel_classify import TOPICS

        for topic in ("macro_policy", "central_bank", "corporate", "crypto",
                      "commodity", "geopolitics", "regulatory", "market_move",
                      "technology", "other"):
            self.assertIn(topic, TOPICS)

    def test_nature_and_regions_defined(self):
        from pipeline.intel_classify import NATURES, REGIONS

        self.assertEqual(set(NATURES), {"fact", "expectation", "opinion", "recap", "notice"})
        for region in ("US", "CN", "EU", "JP", "GLOBAL", "OTHER"):
            self.assertIn(region, REGIONS)


class DeterministicTopicTest(unittest.TestCase):
    def _topic(self, **kw):
        from pipeline.intel_classify import classify_topic_deterministic

        return classify_topic_deterministic(_event(**kw))

    def test_oil_and_metals_are_commodity(self):
        self.assertEqual(self._topic(title="Crude oil inventories rise",
                                     markets=["futures"]), "commodity")
        self.assertEqual(self._topic(title="Gold falls to one-year low"), "commodity")
        self.assertEqual(self._topic(title="Corn, soy basis bids mixed"), "commodity")

    def test_crypto_market(self):
        self.assertEqual(self._topic(title="Bitcoin slides to $57,300",
                                     markets=["crypto"]), "crypto")

    def test_central_bank_keywords(self):
        for title in ("Fed holds rates steady",
                      "ECB keeps policy rate unchanged",
                      "BoJ raises interest rate to 0.5%",
                      "Bank of Korea may hold rates",
                      "Bank of England warns on AI financing",
                      "美联储维持利率不变"):
            self.assertEqual(self._topic(title=title), "central_bank", title)

    def test_macro_policy_keywords(self):
        self.assertEqual(self._topic(title="US CPI rises 3.2% in October"), "macro_policy")
        self.assertEqual(self._topic(title="Nonfarm payrolls beat expectations"), "macro_policy")

    def test_regulatory_notice(self):
        self.assertEqual(
            self._topic(title="REG - Morgan Stanley - ISM-PARTIAL-RETIREMENT"), "regulatory")
        self.assertEqual(self._topic(title="SEC files charges against broker"), "regulatory")

    def test_corporate_earnings(self):
        self.assertEqual(
            self._topic(title="Nvidia quarterly revenue beats estimates",
                        symbols=["NASDAQ:NVDA"]), "corporate")

    def test_market_move_for_recap(self):
        self.assertEqual(self._topic(title="Nasdaq sinks 4% as AI rout deepens"),
                         "market_move")

    def test_unknown_returns_none_not_guess(self):
        """Ambiguous input must fall through to the LLM, never be force-fitted."""
        self.assertIsNone(self._topic(title="Something happened somewhere"))

    def test_deterministic_source_is_recorded(self):
        from pipeline.intel_classify import classify_deterministic

        label = classify_deterministic(_event(title="Bitcoin rallies", markets=["crypto"]))
        self.assertEqual(label["source"], "deterministic")
        self.assertTrue(label["topic"])
        self.assertIn("confidence", label)


class LooseMarketRuleTest(unittest.TestCase):
    """Measured: the strict pattern missed 100% of sampled real recaps.

    Wires write "Treasury Yields Rise in Shortened Trade", not "stocks rise".
    A looser subject+verb rule raised deterministic coverage 69.9% -> 78.9%
    while agreeing with the LLM labels 96.3% of the time.
    """

    def _topic(self, title, **kw):
        from pipeline.intel_classify import classify_topic_deterministic

        return classify_topic_deterministic(
            {"title_en": title, "markets": kw.get("markets", []), "symbols": []})

    def test_real_recap_shapes_are_matched(self):
        for title in (
            "U.S. Treasury Yields Rise in Shortened Post-Thanksgiving Trade",
            "China stocks surge most in two years as Beijing vows support",
            "Dollar rally pauses for Thanksgiving",
            "Asian Markets Mostly Higher as Sentiment Stabilizes",
            "Euro zone bond yields rise with oil after choppy week",
            "Wall St futures surge as investors return from holiday",
        ):
            self.assertEqual(self._topic(title), "market_move", title)

    def test_commodity_wins_over_market_move(self):
        """Palm oil / lithium are commodity stories even though they 'rise'."""
        for title in (
            "Palm oil rises on stronger Dalian vegetable oils",
            "China's lithium hydroxide futures tumble in debut",
            "ARA gasoil stocks drop over 16%",
        ):
            self.assertEqual(self._topic(title), "commodity", title)

    def test_new_commodity_vocabulary(self):
        for title in (
            "Iron ore futures climb on restocking demand",
            "Rubber prices hit one-year high",
            "Platinum and palladium extend gains",
        ):
            self.assertEqual(self._topic(title), "commodity", title)

    def test_non_market_titles_still_abstain(self):
        for title in (
            "Something happened somewhere",
            "Company announces board reshuffle",
        ):
            self.assertIsNone(self._topic(title), title)

    def test_dollar_alone_does_not_force_market_move(self):
        """A policy story mentioning the dollar is not automatically a recap."""
        self.assertNotEqual(
            self._topic("Fed weighs dollar weakness in policy review"), "market_move")


class IndexSessionAndFundingTest(unittest.TestCase):
    """Two more measured gaps closed after the loose market rule."""

    def _topic(self, title):
        from pipeline.intel_classify import classify_topic_deterministic

        return classify_topic_deterministic(
            {"title_en": title, "markets": [], "symbols": []})

    def test_index_session_lines(self):
        for title in (
            "Shenzhen Composite Index Opens 0.4% Higher at 1900.89",
            "Shanghai Composite Index Opens 0.2% Higher at 3482.38",
            "Nikkei average closes lower",
        ):
            self.assertEqual(self._topic(title), "market_move", title)

    def test_flash_macro_releases(self):
        for title in (
            "FRANCE NOV FLASH HICP -0.7% M/M (0.4% OCT)",
            "EUROZONE NOV FLASH CPI 2.1% Y/Y",
        ):
            self.assertEqual(self._topic(title), "macro_policy", title)

    def test_funding_events_are_macro(self):
        for title in (
            "Sweden's borrowing need remains high despite stronger economy",
            "Treasury announces bond issuance schedule",
        ):
            self.assertEqual(self._topic(title), "macro_policy", title)

    def test_borrowing_does_not_false_positive_on_plain_stories(self):
        self.assertIsNone(self._topic("Something unrelated happened yesterday"))


class RegionInferenceTest(unittest.TestCase):
    def _region(self, **kw):
        from pipeline.intel_classify import infer_region

        return infer_region(_event(**kw))

    def test_us_symbols_are_us(self):
        self.assertEqual(self._region(symbols=["NASDAQ:NVDA"], title="Nvidia"), "US")

    def test_cn_symbols_are_cn(self):
        self.assertEqual(self._region(symbols=["HKEX:HSI"], title="恒生指数"), "CN")

    def test_index_symbols_are_global_not_misattributed(self):
        """TVC:/FX: prefixes deliberately carry no country; must not guess."""
        self.assertIn(self._region(symbols=["TVC:DXY"], title="Dollar index"),
                      ("GLOBAL", "OTHER", None))

    def test_title_keyword_fallback(self):
        self.assertEqual(self._region(title="Japan CPI rises", symbols=[]), "JP")

    def test_unknown_region_is_none(self):
        self.assertIsNone(self._region(title="Generic market update", symbols=[]))


class NatureTest(unittest.TestCase):
    def _nature(self, title):
        from pipeline.intel_classify import infer_nature

        return infer_nature(_event(title=title))

    def test_price_recap_detected(self):
        self.assertEqual(self._nature("Gold falls 3% to one-year low"), "recap")

    def test_expectation_detected(self):
        self.assertEqual(self._nature("Analysts expect Fed to cut in March"), "expectation")

    def test_notice_detected(self):
        self.assertEqual(self._nature("REG - Notice of partial retirement"), "notice")

    def test_fact_is_default(self):
        """A plain statement of what happened is 'fact'; movement verbs are recap."""
        self.assertEqual(self._nature("Treasury announces auction results"), "fact")

    def test_yield_movement_is_recap(self):
        self.assertEqual(self._nature("Treasury yields rise after auction"), "recap")


class LabelShapeTest(unittest.TestCase):
    def test_deterministic_label_has_required_fields(self):
        from pipeline.intel_classify import classify_deterministic

        label = classify_deterministic(_event(title="Bitcoin rallies", markets=["crypto"]))
        for field in ("topic", "nature", "region", "gist", "confidence", "source", "title"):
            self.assertIn(field, label)

    def test_gist_is_empty_for_deterministic(self):
        """Deterministic layer classifies; only the LLM writes prose."""
        from pipeline.intel_classify import classify_deterministic

        label = classify_deterministic(_event(title="Bitcoin rallies", markets=["crypto"]))
        self.assertEqual(label["gist"], "")

    def test_title_is_captured_on_the_label(self):
        """intel_events is not persisted, so the label must carry its own title."""
        from pipeline.intel_classify import classify_deterministic

        label = classify_deterministic(_event(title="Bitcoin rallies", markets=["crypto"]))
        self.assertEqual(label["title"], "Bitcoin rallies")

    def test_batch_helper_returns_only_classified(self):
        from pipeline.intel_classify import classify_batch_deterministic

        events = [
            _event(title="Bitcoin slides", markets=["crypto"], event_id="e1"),
            _event(title="Something happened somewhere", markets=[], symbols=[], event_id="e2"),
            _event(title="Gold rises", markets=["futures"], event_id="e3"),
        ]
        out = classify_batch_deterministic(events)
        # "Something happened somewhere" is genuinely ambiguous -> abstain.
        self.assertEqual(len(out), 2)
        self.assertTrue(all(v["source"] == "deterministic" for v in out.values()))
        self.assertTrue(all(v["topic"] for v in out.values()))


class CoverageTest(unittest.TestCase):
    def test_coverage_is_meaningful_on_realistic_mix(self):
        from pipeline.intel_classify import classify_batch_deterministic

        events = [
            _event(title="Bitcoin slides to $57,300", markets=["crypto"], event_id="c1"),
            _event(title="Crude oil rises on supply fears", markets=["futures"], event_id="c2"),
            _event(title="Fed holds rates steady", event_id="c3"),
            _event(title="US CPI rises 3.2%", event_id="c4"),
            _event(title="Nvidia revenue beats", symbols=["NASDAQ:NVDA"], event_id="c5"),
            _event(title="Random unrelated headline", markets=[], symbols=[], event_id="c6"),
            _event(title="Another vague statement", markets=[], symbols=[], event_id="c7"),
        ]
        out = classify_batch_deterministic(events)
        self.assertGreaterEqual(len(out), 5)


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        import asyncio
        import tempfile

        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_save_and_load_roundtrip(self):
        from pipeline.intel_classify import load_labels, save_labels

        labels = {"e1": {"topic": "crypto", "region": "US", "nature": "fact",
                         "gist": "比特币下跌", "confidence": 1.0, "source": "deterministic"}}
        self.assertEqual(save_labels(labels, run_id="r1"), 1)
        back = load_labels(["e1"])
        self.assertEqual(back["e1"]["topic"], "crypto")
        self.assertEqual(back["e1"]["gist"], "比特币下跌")

    def test_resave_updates_in_place(self):
        from pipeline.intel_classify import load_labels, save_labels

        save_labels({"e1": {"topic": "crypto", "nature": "fact", "confidence": 1.0,
                            "source": "deterministic"}})
        save_labels({"e1": {"topic": "corporate", "nature": "fact", "confidence": 0.8,
                            "source": "llm"}})
        back = load_labels(["e1"])
        self.assertEqual(back["e1"]["topic"], "corporate")
        self.assertEqual(back["e1"]["source"], "llm")

    def test_load_missing_returns_empty(self):
        from pipeline.intel_classify import load_labels

        self.assertEqual(load_labels(["nope"]), {})
        self.assertEqual(load_labels([]), {})

    def test_save_empty_is_noop(self):
        from pipeline.intel_classify import save_labels

        self.assertEqual(save_labels({}), 0)


class SummaryTest(unittest.TestCase):
    def test_summary_counts_and_sorts(self):
        from pipeline.intel_classify import topic_summary

        labels = {"a": {"topic": "crypto"}, "b": {"topic": "crypto"},
                  "c": {"topic": "commodity"}}
        out = topic_summary(labels)
        self.assertEqual(out[0]["topic"], "crypto")
        self.assertEqual(out[0]["count"], 2)
        self.assertAlmostEqual(sum(x["share"] for x in out), 1.0, places=3)

    def test_empty_summary(self):
        from pipeline.intel_classify import topic_summary

        self.assertEqual(topic_summary({}), [])


class ClassifyAllTest(unittest.TestCase):
    def setUp(self):
        import asyncio
        import tempfile

        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_deterministic_first_then_persisted(self):
        from pipeline.intel_classify import classify_all, load_labels

        events = [{"event_id": "e1", "title_en": "Bitcoin slides", "markets": ["crypto"],
                   "symbols": []}]
        out = classify_all(events, use_llm=False)
        self.assertIn("e1", out)
        self.assertEqual(load_labels(["e1"])["e1"]["topic"], "crypto")

    def test_second_run_skips_known_events(self):
        from pipeline.intel_classify import classify_all

        events = [{"event_id": "e1", "title_en": "Bitcoin slides",
                   "markets": ["crypto"], "symbols": []}]
        classify_all(events, use_llm=False)
        second = classify_all(events, use_llm=False)
        self.assertEqual(second, {}, "known events must not be re-classified")

    def test_no_events_is_safe(self):
        from pipeline.intel_classify import classify_all

        self.assertEqual(classify_all([], use_llm=False), {})


if __name__ == "__main__":
    unittest.main()