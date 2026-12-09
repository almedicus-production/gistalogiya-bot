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
        self.assertTrue(r.is_free_item("q", 10, lim))
        self.assertFalse(r.is_free_item("q", 11, lim))
        self.assertFalse(r.is_free_item("q", 0, lim))
        self.assertEqual(r.parse_limit_args(["savol", "30"]), ("q", 30))
        self.assertEqual(r.parse_limit_args(["foo", "30"]), (None, None))

    def test_targets(self):
        self.assertEqual(r.parse_target("/grant 123456"), "123456")
        self.assertEqual(r.parse_target("/grant"), "")
        self.assertEqual(r.id_from_text("👤 Ali\nID: 8007230026\n💰"), 8007230026)
        self.assertIsNone(r.id_from_text("no id here"))


class InitDataTest(unittest.TestCase):
    TOKEN = "123456:TEST-token"

    def sign(self, fields):
        import hashlib
        import hmac
        from urllib.parse import urlencode
        check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
        secret = hmac.new(b"WebAppData", self.TOKEN.encode(), hashlib.sha256).digest()
        return urlencode({**fields, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})

    def test_valid_and_tampered(self):
        fields = {"auth_date": "1000", "query_id": "x", "user": '{"id":42,"first_name":"A"}'}
        data = self.sign(fields)
        self.assertEqual(r.verify_init_data(data, self.TOKEN, now=1500)["id"], 42)
        self.assertIsNone(r.verify_init_data(data.replace("42", "43"), self.TOKEN, now=1500))
        self.assertIsNone(r.verify_init_data(data, "999:other", now=1500))
        self.assertIsNone(r.verify_init_data(data, self.TOKEN, now=1000 + 8 * 24 * 3600))
        self.assertIsNone(r.verify_init_data("", self.TOKEN))
        self.assertIsNone(r.verify_init_data("user=%7B%7D", self.TOKEN))


if __name__ == "__main__":
    unittest.main()
