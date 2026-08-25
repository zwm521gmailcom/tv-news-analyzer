import unittest
from datetime import date, timedelta

from core.premium_backfill import build_snapshot_from_closes, compute_horizon_means
from scripts.backfill_missing_premium import _chart_payload_to_closes, _fred_csv_to_closes


class PremiumBackfillTest(unittest.TestCase):
    def test_fred_csv_to_closes_reads_observations(self):
        csv_text = "observation_date,RVXCLS\n2026-08-24,21.5\n2026-08-25,."

        result = _fred_csv_to_closes(csv_text)

        self.assertEqual(result, {date(2026, 8, 24): 21.5})

    def test_chart_payload_to_closes_reads_yahoo_chart_rows(self):
        payload = {
            "chart": {
                "result": [{
                    "timestamp": [1787529600, 1787616000],
                    "indicators": {"quote": [{"close": [12.5, None]}]},
                }],
                "error": None,
            }
        }

        result = _chart_payload_to_closes(payload)

        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(next(iter(result.values())), 12.5)

    def test_compute_horizon_means_uses_calendar_window(self):
        end = date(2026, 8, 25)
        closes = {
            end - timedelta(days=offset): 100.0 + offset
            for offset in range(0, 511)
        }

        result = compute_horizon_means(closes, end_date=end)

        self.assertEqual(set(result), {200, 300, 365, 400, 500})
        self.assertAlmostEqual(result[200], 300.0)
        self.assertAlmostEqual(result[500], 600.0)

    def test_build_snapshot_keeps_recent_assets_as_partial_data(self):
        end = date(2026, 8, 25)
        closes = {
            end - timedelta(days=offset): 100.0 + offset
            for offset in range(0, 221)
        }

        snapshot = build_snapshot_from_closes(
            ticker="NEW-USD",
            category="crypto",
            closes=closes,
            end_date=end,
            source="test",
        )

        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot["data_points"], 1)
        self.assertIsNone(snapshot["ma_500"])
        self.assertIsNotNone(snapshot["ma_200"])

    def test_build_snapshot_returns_none_without_any_horizon(self):
        end = date(2026, 8, 25)
        closes = {end: 100.0}

        self.assertIsNone(build_snapshot_from_closes(
            ticker="NO-DATA",
            category="crypto",
            closes=closes,
            end_date=end,
            source="test",
        ))


if __name__ == "__main__":
    unittest.main()
