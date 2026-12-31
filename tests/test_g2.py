import unittest
from unittest import mock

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
    def __init__(self, login=200, take=200):
        self.login, self.take, self.sent = login, take, None

    def post(self, url, json=None, headers=None, **k):
        if "identitytoolkit" in url:
            return Resp(self.login, {"idToken": "t", "localId": "u"} if self.login == 200 else {"error": {"message": "X"}})
        self.sent = (url, json, headers)
        return Resp(self.take, {"ok": True, "stars": sum(1 for r in json["rows"] if r.get("star")), "total": len(json["rows"])})

    def get(self, url, **k):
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
        g2.save_input({"asof": "2026-12-30", "stocks": [stock("0001", 0.2), stock("0002", 0.9), stock("0003", 0.1),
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

    def test_not_set(self):
        self.assertIn("未設定", g2.run({}))
        self.assertIn("形式", g2.run({"G2_LINK": "http://x/#un_1"}))

    def test_error_hides_key(self):
        out = g2.run(ENV, Session(take=401))
        self.assertIn("401", out)
        self.assertNotIn("a" * 20, out)


if __name__ == "__main__":
    unittest.main()
