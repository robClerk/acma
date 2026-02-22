from __future__ import annotations

import unittest

from australia_outline_data import AUS_OUTLINE_LODS, AUS_OUTLINE_POINT_COUNT, AUS_OUTLINE_POLYGONS


class TestAustraliaOutlineData(unittest.TestCase):
    def test_outline_lods_present(self) -> None:
        self.assertIn("low", AUS_OUTLINE_LODS)
        self.assertIn("medium", AUS_OUTLINE_LODS)
        self.assertIn("high", AUS_OUTLINE_LODS)
        self.assertTrue(AUS_OUTLINE_LODS["low"])
        self.assertTrue(AUS_OUTLINE_LODS["medium"])
        self.assertTrue(AUS_OUTLINE_LODS["high"])

    def test_outline_has_at_least_5000_points(self) -> None:
        self.assertGreaterEqual(AUS_OUTLINE_POINT_COUNT, 5000)

    def test_outline_bounds_reasonable(self) -> None:
        all_points = [pt for poly in AUS_OUTLINE_POLYGONS for pt in poly]
        self.assertTrue(all_points)
        lons = [p[0] for p in all_points]
        lats = [p[1] for p in all_points]
        self.assertGreaterEqual(min(lons), 112.0)
        self.assertLessEqual(max(lons), 154.5)
        self.assertGreaterEqual(min(lats), -45.5)
        self.assertLessEqual(max(lats), -10.0)


if __name__ == "__main__":
    unittest.main()
