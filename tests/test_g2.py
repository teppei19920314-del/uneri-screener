import unittest
from unittest import mock

import pandas as pd

from uneri import g2

LINK = "https://example.workers.dev/#un_" + "a" * 64


def stock(c, pos, **k):
    return {"c": c, "n": "会社" + c, "m": "プライム", "s": "機械", "p": 110.0, "lo": 100.0, "hi": 200.0, "pos": pos,
            "sw": 3, "amp": 0.6, "tr": 0.0, "tv": 50.0, "sup": 0.1, "ma": False, **k}


class Resp:
    def __init__(self, code, body):
        self.status_code, self._b, self.headers = code, body, {"content-type": "application/json"}

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Session:
    def __init__(self, login=200, take=200, lots=()):
        self.lots = lots
        self.login, self.take, self.sent = login, take, None

    def post(self, url, json=None, headers=None, **k):
        if "identitytoolkit" in url:
            return Resp(self.login, {"idToken": "t", "localId": "u"} if self.login == 200 else {"error": {"message": "X"}})
        self.sent = (url, json, headers)
        return Resp(self.take, {"ok": True, "stars": sum(1 for r in json["rows"] if r.get("star")), "total": len(json["rows"])})

    def get(self, url, **k):
        if url.endswith("/lots"):
            if self.lots is None:
                return Resp(500, {})
            f = lambda v: {"booleanValue": v} if isinstance(v, bool) else {"stringValue": v} if isinstance(v, str) else {"doubleValue": v}
            return Resp(200, {"documents": [{"name": f"x/{i}", "fields": {a: f(b) for a, b in d.items()}} for i, d in enumerate(self.lots)]})
        if url.endswith("watchTargets"):
            return Resp(200, {"fields": {"t": {"mapValue": {"fields": {"0002": {"integerValue": "120"}}}}}})
        return Resp(200, {"fields": {"codes": {"arrayValue": {"values": [{"stringValue": "0002"}, {"stringValue": "9999"}]}}}})


ENV = {"G2_LINK": LINK, "NOTIFY_EMAIL": "a", "NOTIFY_PASSWORD": "b",
       "FIREBASE_CONFIG": '{apiKey:"k", projectId:"p", appId:"i"}'}


class TestG2(unittest.TestCase):
    def setUp(self):
        self.kept = {}
        for name, f in (("write_json_gz", lambda p, d: self.kept.update(d=d)), ("read_json_gz", lambda p: self.kept.get("d"))):
            m = mock.patch.object(g2, name, f)
            m.start()
            self.addCleanup(m.stop)
        g2.save_input({"asof": "2026-12-30", "stocks": [stock("0001", 0.2), stock("0002", 0.9, p=190.0, sup=0.9), stock("0003", 0.1, sw=4),
                                                         stock("0004", 0.1, sw=2), stock("0005", 0.1, tv=None)]})

    def test_top_and_stars(self):
        s = Session()
        self.assertIn("送りました(★1・全部で3銘柄)", g2.run(ENV, s))
        url, body, headers = s.sent
        self.assertEqual(url, "https://example.workers.dev/api/uneri")
        self.assertEqual([(r["c"], r.get("rank"), r.get("star")) for r in body["rows"]],
                         [("0003", 1, None), ("0001", 2, None), ("0002", None, True)])
        self.assertEqual(body["rows"][2]["tgt"], 120)
        self.assertAlmostEqual(body["rows"][0]["valley"], 100.0)
        self.assertTrue(body["stars"])

    def test_star_failure_keeps_old(self):
        s = Session(login=400)
        self.assertIn("読めませんでした", g2.run(ENV, s))
        self.assertFalse(s.sent[1]["stars"])

    def test_floor_skips_shocks(self):
        weeks = pd.date_range("2016-01-08", "2026-12-25", freq="W-FRI")
        low = pd.DataFrame({"0001": 100.0, "0002": 100.0, "0003": float("nan")}, index=weeks)
        low.loc["2016-06-10", "0001"] = 1      # 10年より前は見ない
        low.loc["2020-03-20", "0001"] = 40     # コロナ
        low.loc["2024-08-09", "0001"] = 50     # 急落
        low.loc["2025-04-11", "0001"] = 55     # 関税
        low.loc["2022-10-07", "0001"] = 80
        low.loc["2020-06-05", "0002"] = 70     # 期間の外は残す
        self.assertEqual(g2.floors(low), {"0001": 80.0, "0002": 70.0})

    def test_floors_for_the_page(self):
        weeks = pd.date_range("2020-01-10", "2026-12-25", freq="W-FRI")
        low = pd.DataFrame({"0001": 90.0, "0002": 500.0}, index=weeks)
        low.loc["2020-03-13", "0001"] = 50  # コロナの週は使わない
        data = {"asof": "2026-12-30", "stocks": [stock("0001", 0.1), stock("0002", 0.1), stock("0003", 0.1)]}
        got = g2.with_floors(data, low)
        self.assertEqual([s.get("fl") for s in got["stocks"]], [90.0, got["stocks"][1]["p"], None])  # 株価より上にはしない
        self.assertNotIn("fl", data["stocks"][0])
        self.assertEqual(g2.with_floors(data)["stocks"], data["stocks"])

    def test_order_by_distance(self):
        weeks = pd.date_range("2020-01-10", "2026-12-25", freq="W-FRI")
        low = pd.DataFrame({"0001": 100.0, "0002": 100.0, "0003": 105.0, "0004": 84.0}, index=weeks)
        g2.save_input({"asof": "2026-12-30", "stocks": [stock("0001", 0.1), stock("0002", 0.1, sw=6), stock("0003", 0.1, sw=4),
                                                         stock("0004", 0.9, sw=9)]}, low)
        d = self.kept["d"]
        self.assertEqual(d["top"], ["0003", "0002", "0001"])  # 0004 は底の1.3倍より上。同じ近さなら、うねりの多い順
        self.assertEqual(d["stocks"][2]["fl"], 105.0)

    def test_negative_equity(self):
        g2.save_input({"asof": "2026-12-30", "stocks": [stock("0001", 0.1, eq=-0.1), stock("0002", 0.1, eq=-0.1),
                                                         stock("0003", 0.1, eq=0.0), stock("0004", 0.1)]})
        self.assertEqual(self.kept["d"]["top"], ["0003", "0004"])
        s = Session()
        g2.run(ENV, s)
        self.assertIn(("0002", True), [(r["c"], r.get("star")) for r in s.sent[1]["rows"]])  # ★は外さない

    def test_lots(self):
        s = Session(lots=[{"code": "0005", "name": "旧名", "target": 90.0, "shares": 100.0, "done": False, "order": 2.0},
                          {"code": "0002", "target": 120.0, "shares": 200.0, "done": True, "order": 1.0},
                          {"code": "9998", "name": "一覧にない会社", "done": False, "order": 3.0}, {"code": "", "order": 4.0}])
        g2.run(ENV, s)
        self.assertEqual(s.sent[1]["lots"], [{"c": "0002", "n": "会社0002", "t": 120.0, "q": 200.0, "d": True},
                                             {"c": "0005", "n": "会社0005", "t": 90.0, "q": 100.0, "d": False},
                                             {"c": "9998", "n": "一覧にない会社", "d": False}])
        self.assertIn("0005", [r["c"] for r in s.sent[1]["rows"]])

    def test_lots_failure_keeps_stars(self):
        s = Session(lots=None)
        self.assertIn("(ロットは読めませんでした", g2.run(ENV, s))
        self.assertTrue(s.sent[1]["stars"])
        self.assertIsNone(s.sent[1]["lots"])

    def test_not_set(self):
        self.assertIn("未設定", g2.run({}))
        self.assertIn("形式", g2.run({"G2_LINK": "http://x/#un_1"}))

    def test_error_hides_key(self):
        out = g2.run(ENV, Session(take=401))
        self.assertIn("401", out)
        self.assertNotIn("a" * 20, out)


if __name__ == "__main__":
    unittest.main()
