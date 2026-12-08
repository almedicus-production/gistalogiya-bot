import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import admin_settings as r  # noqa: E402


class AdminSettingsTest(unittest.TestCase):
    def test_card(self):
        self.assertEqual(r.normalize_card("9860 0801-2848 3288"), "9860080128483288")
        self.assertEqual(r.normalize_card("1234"), "")
        self.assertEqual(r.format_card("9860080128483288"), "9860 0801 2848 3288")

    def test_username(self):
        self.assertEqual(r.normalize_username("@Almedicus"), "Almedicus")
        self.assertEqual(r.normalize_username("https://t.me/Almedicus/"), "Almedicus")
        self.assertEqual(r.normalize_username("@ab"), "")

    def test_price(self):
        self.assertEqual(r.normalize_price("19 990 so'm"), "19990")
        self.assertEqual(r.normalize_price("19.990"), "19990")
        self.assertEqual(r.normalize_price("500"), "")
        self.assertEqual(r.format_price("19990"), "19 990 so'm")

    def test_channel(self):
        self.assertEqual(r.normalize_channel("https://t.me/almedicus"), "almedicus")
        self.assertEqual(r.normalize_channel("@almedicus"), "almedicus")
        self.assertEqual(r.normalize_channel("x"), "")

    def test_limits(self):
        self.assertEqual(r.free_limits(None), r.DEFAULT_FREE_LIMITS)
        self.assertEqual(r.free_limits({"q": 30, "c": "bad", "p": True})["q"], 30)
        self.assertEqual(r.free_limits({"c": "bad"})["c"], 15)
        lim = r.free_limits({})
        self.assertTrue(r.is_free_item("q", 20, lim))
        self.assertFalse(r.is_free_item("q", 21, lim))
        self.assertFalse(r.is_free_item("q", 0, lim))
        self.assertEqual(r.parse_limit_args(["savol", "30"]), ("q", 30))
        self.assertEqual(r.parse_limit_args(["foo", "30"]), (None, None))

    def test_targets(self):
        self.assertEqual(r.parse_target("/grant 123456"), "123456")
        self.assertEqual(r.parse_target("/grant"), "")
        self.assertEqual(r.id_from_text("👤 Ali\nID: 8007230026\n💰"), 8007230026)
        self.assertIsNone(r.id_from_text("no id here"))


if __name__ == "__main__":
    unittest.main()
