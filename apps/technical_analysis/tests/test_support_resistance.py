"""Unit tests for the Automatic Support & Resistance Detection Engine."""

from __future__ import annotations

import math
import time
from datetime import date, timedelta

from django.test import SimpleTestCase

from apps.technical_analysis.engines.support_resistance import (
    OHLCVBar,
    calculate_atr_series,
    calculate_rolling_avg_volume,
    cluster_swings,
    detect_support_resistance,
    detect_swing_points,
    resample_bars,
)


def _make_bars(prices: list[tuple[float, float, float, float, float]], start: date | None = None) -> list[OHLCVBar]:
    d = start or date(2025, 1, 1)
    out: list[OHLCVBar] = []
    cur = d
    for o, h, l, c, v in prices:
        # Skip Fridays & Saturdays (NEPSE weekend)
        while cur.weekday() in (4, 5):
            cur += timedelta(days=1)
        out.append(OHLCVBar(cur, o, h, l, c, v))
        cur += timedelta(days=1)
    return out


class SupportResistanceEngineTests(SimpleTestCase):
    def test_swing_high_and_low_detection(self):
        # Clear peak at index 4 (high=120) and trough at index 9 (low=90)
        seq = [
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (104, 110, 103, 109, 1000),
            (109, 115, 108, 114, 1000),
            (114, 120, 113, 116, 2500),  # swing high
            (116, 117, 110, 111, 1000),
            (111, 112, 104, 105, 1000),
            (105, 106, 98, 99, 1000),
            (99, 100, 94, 95, 1000),
            (95, 96, 90, 94, 2800),      # swing low
            (94, 100, 93, 99, 1000),
            (99, 105, 98, 104, 1000),
            (104, 109, 103, 108, 1000),
            (108, 112, 107, 111, 1000),
        ]
        bars = _make_bars(seq)
        avg_v = calculate_rolling_avg_volume(bars, 10)
        swings = detect_swing_points(bars, avg_v, left=3, right=3)
        highs = [s for s in swings if s.kind == "high"]
        lows = [s for s in swings if s.kind == "low"]
        self.assertTrue(any(s.index == 4 and s.price == 120 for s in highs))
        self.assertTrue(any(s.index == 9 and s.price == 90 for s in lows))

    def test_clustering_and_no_overlapping_zones(self):
        bars = _make_bars([
            (100 + math.sin(i / 4) * 15, 103 + math.sin(i / 4) * 15, 97 + math.sin(i / 4) * 15, 100 + math.sin(i / 4) * 15, 1500)
            for i in range(120)
        ])
        avg_v = calculate_rolling_avg_volume(bars, 20)
        swings = detect_swing_points(bars, avg_v, left=3, right=3)
        zones = cluster_swings(swings, tolerance=4.0, half_thickness=1.5)
        self.assertGreater(len(zones), 0)
        # Verify strictly non-overlapping after merge
        for i in range(1, len(zones)):
            self.assertGreater(zones[i]["lower"], zones[i - 1]["upper"])

    def test_distinct_touch_counting_not_every_candle_inside_zone(self):
        # Price sits flat around 100 for 8 consecutive candles, bounces to 115, returns once to 100
        seq: list[tuple[float, float, float, float, float]] = []
        for _ in range(5):
            seq.append((112, 114, 110, 112, 1000))
        # 8 consecutive candles inside ~99-101 -> should count as ONE touch, not 8
        for _ in range(8):
            seq.append((100, 101, 99, 100, 1200))
        for _ in range(8):
            seq.append((114, 116, 112, 115, 1000))
        # Second distinct touch with high volume
        seq.append((102, 103, 99.5, 101, 3500))
        for _ in range(8):
            seq.append((113, 116, 111, 115, 1000))
        bars = _make_bars(seq)
        res = detect_support_resistance(bars, sensitivity="high", timeframes=["1D"])
        sup_100 = [z for z in res["zones"] if z["lower_price"] <= 100.5 <= z["upper_price"]]
        self.assertTrue(len(sup_100) >= 1)
        # Must NOT count all 9 candles inside 99-101 as 9 separate touches
        self.assertLessEqual(sup_100[0]["touch_count"], 3)

    def test_breakout_and_role_reversal(self):
        # Oscillate between 100 and 120, then break cleanly above 120 to 135 with volume
        seq: list[tuple[float, float, float, float, float]] = []
        pattern = [102, 108, 115, 120, 114, 107, 101, 106, 113, 120, 115, 108, 100, 107, 114, 119, 113, 106]
        for p in pattern * 2:
            seq.append((p - 1, p + 1, p - 2, p, 1000))
        # Breakout candles above 120 with 2.5x volume
        for p in [124, 128, 132, 130, 122, 126, 134, 136]:
            seq.append((p - 1, p + 2, p - 2, p, 2600))
        bars = _make_bars(seq)
        res = detect_support_resistance(bars, sensitivity="medium", timeframes=["1D"])
        reversed_zones = [z for z in res["zones"] if z["role_reversed"] and z["zone_type"] == "support"]
        self.assertTrue(len(reversed_zones) >= 1)
        self.assertTrue(reversed_zones[0]["breakout_confirmed"])

    def test_multitimeframe_resampling_and_performance_1000_bars(self):
        seq = [
            (
                500 + math.sin(i / 12) * 45 + math.sin(i / 3) * 8,
                506 + math.sin(i / 12) * 45 + math.sin(i / 3) * 8,
                494 + math.sin(i / 12) * 45 + math.sin(i / 3) * 8,
                500 + math.sin(i / 12) * 45 + math.sin(i / 3) * 8,
                50000 + (i % 7) * 15000,
            )
            for i in range(1000)
        ]
        bars = _make_bars(seq, start=date(2021, 1, 1))
        weekly = resample_bars(bars, "1W")
        monthly = resample_bars(bars, "1M")
        self.assertLess(len(weekly), len(bars) // 3)
        self.assertLess(len(monthly), len(weekly) // 3)

        t0 = time.perf_counter()
        res = detect_support_resistance(bars, sensitivity="medium", timeframes=["1D", "1W", "1M"])
        elapsed_ms = (time.perf_counter() - t0) * 1000
        self.assertLess(elapsed_ms, 500.0)
        self.assertGreater(len(res["zones"]), 0)
        self.assertFalse(res["intraday_available"])
