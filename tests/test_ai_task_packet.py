import math
import unittest


class AITaskPacketTest(unittest.TestCase):
    def _packet(self, **overrides):
        from pipeline.ai_task_packet import build_task_packet

        payload = {
            "run_id": "run-1",
            "job_type": "daily_ai",
            "business_date": "2026-08-30",
            "input_cutoff": 1788105900,
            "news": [
                {
                    "id": "n-1",
                    "title": "Gold rises",
                    "short_desc": "A short update",
                    "published": 1788105000,
                    "provider": "Reuters",
                    "market": "commodity",
                    "symbols": ["GC=F"],
                }
            ],
            "positions": [{"id": 7, "ticker": "BTC-USD", "current_status": "open"}],
            "decisions": [{"id": 8, "ticker": "BTC-USD", "action": "hold"}],
            "trade_history": [{"position_id": 6, "ticker": "ETH-USD", "realized_pnl": 12.0}],
            "period_history": [{"period": "daily", "period_end": 1788104000}],
            "global_history": [{"id": "g-1", "generated_at": 1788104000}],
            "risk": {"max_position_usd": 100.0, "max_ticker_usd": 500.0},
            "prices": {"BTC-USD": {"price": 60000.0, "as_of": 1788105000}},
        }
        payload.update(overrides)
        return build_task_packet(**payload)

    def test_packet_hash_is_stable_and_contains_timestamped_news(self):
        first = self._packet()
        second = self._packet(
            risk={"max_ticker_usd": 500.0, "max_position_usd": 100.0},
            prices={"BTC-USD": {"as_of": 1788105000, "price": 60000.0}},
        )

        self.assertEqual(first["input_hash"], second["input_hash"])
        self.assertIn("[Reuters/commodity]", first["news_text"])
        self.assertIn("Gold rises", first["news_text"])
        self.assertIn("1788105000", first["news_text"])

    def test_period_and_global_history_are_separate_sections(self):
        packet = self._packet()

        self.assertEqual(packet["history_context"]["period_insights"], packet["period_history"])
        self.assertEqual(packet["history_context"]["global_narrative"], packet["global_history"])
        self.assertNotIn("global_history", packet["history_context"]["period_insights"])

    def test_packet_rejects_non_finite_values(self):
        with self.assertRaises(ValueError):
            self._packet(prices={"BTC-USD": {"price": math.nan, "as_of": 1788105000}})

    def test_packet_does_not_mutate_input_rows(self):
        rows = [{"id": "n-1", "published": 1788105000, "title": "Title"}]
        self._packet(news=rows)
        self.assertNotIn("relative_time", rows[0])
        self.assertNotIn("formatted", rows[0])


if __name__ == "__main__":
    unittest.main()
