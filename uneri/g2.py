"""G2連携: 毎日の更新のあとに、★の銘柄とうねり底の上位を、自分の「監視リスト」アプリ(Even G2用)へ送る。

必要な設定(GitHubのSecrets)
  G2_LINK … 監視リストアプリの「設定」→「うねり底とつなぐ」で作った文字列
  NOTIFY_EMAIL / NOTIFY_PASSWORD(と変数 FIREBASE_CONFIG) … ★と目標価格を読むため(通知と同じもの)

G2_LINK がなければ何もしない。★を読めなかったときは、うねり底の上位だけを送る(前回の★は受け取る側に残る)。
"""
from __future__ import annotations

import re

import requests

from .notify import WORK, Firestore, bottom_range, sign_in
from .util import read_json_gz, write_json_gz

INPUT = WORK / "g2-input.json.gz"
TOP = 30
MAX_STARS = 200


def fields(s: dict) -> dict:
    """送る項目だけ。"""
    sup, p = s.get("sup"), s.get("p")
    out = {k: s.get(k) for k in ("c", "n", "s", "p", "lo", "hi", "pos", "dv", "eq", "sw", "ma", "x10")}
    out["valley"] = round(p / (1 + sup), 1) if p and sup is not None and sup > -1 else None
    out["bot"] = bottom_range(s)
    return {k: v for k, v in out.items() if v is not None and v is not False}


def at_bottom(s: dict) -> bool:
    """「うねり底」の画面の初期設定(10年)と同じ条件。index.html の passesChart と DEFAULTS を直すときは、ここも直す。"""
    pos, tr = s.get("pos"), s.get("tr")
    return (pos is not None and pos <= 0.30 and (s.get("sw") or 0) >= 3 and (s.get("amp") or 0) >= 0.5
            and (tr is None or tr >= -0.05) and s.get("tv") is not None and s["tv"] >= 10
            and s.get("m") in ("プライム", "スタンダード", "グロース"))


def save_input(data: dict) -> None:
    top = sorted((s for s in data["stocks"] if at_bottom(s)), key=lambda s: s["pos"])[:TOP]
    write_json_gz(INPUT, {"asof": data["asof"], "top": [s["c"] for s in top],
                          "stocks": [fields(s) for s in data["stocks"]]})


def payload(data: dict, watch: list[str] | None, targets: dict) -> dict:
    by = {s["c"]: s for s in data["stocks"]}
    rows = {c: {**by[c], "rank": i + 1} for i, c in enumerate(data["top"])}
    for c in list(dict.fromkeys(watch or []))[:MAX_STARS]:
        if c not in by:
            continue
        r = rows.setdefault(c, dict(by[c]))
        r["star"] = True
        t = targets.get(c)
        if isinstance(t, (int, float)) and not isinstance(t, bool) and t > 0:
            r["tgt"] = t
    return {"asof": data["asof"], "stars": watch is not None, "rows": list(rows.values())}


def run(env: dict, session=None) -> str:
    link = (env.get("G2_LINK") or "").strip()
    if not link:
        return "未設定のため送りません(G2_LINK)"
    m = re.fullmatch(r"(https://[a-z0-9.-]+)/#(un_[0-9a-f]{64})", link)
    if not m:
        return "G2_LINK の形式が違います。監視リストアプリの設定で作り直してください"
    data = read_json_gz(INPUT)
    if not data:
        return "送るデータがありません"
    from .main import parse_firebase_config

    watch, targets, note = None, {}, ""
    cfg = parse_firebase_config(env.get("FIREBASE_CONFIG"))
    if cfg and env.get("NOTIFY_EMAIL") and env.get("NOTIFY_PASSWORD"):
        try:
            token, uid = sign_in(cfg["apiKey"], env["NOTIFY_EMAIL"], env["NOTIFY_PASSWORD"], session)
            fs = Firestore(cfg["projectId"], token, session)
            targets = (fs.get(f"users/{uid}/settings/watchTargets") or {}).get("t") or {}
            watch = (fs.get(f"users/{uid}/settings/watch") or {}).get("codes") or []
        except Exception as e:
            note = f"(★は読めませんでした: {type(e).__name__})"
    else:
        note = "(★は未設定: NOTIFY_EMAIL・NOTIFY_PASSWORD・FIREBASE_CONFIG)"
    r = (session or requests.Session()).post(m[1] + "/api/uneri", json=payload(data, watch, targets), timeout=30,
                                             headers={"Authorization": f"Bearer {m[2]}"}, allow_redirects=False)
    if r.status_code != 200:
        why = "鍵が違います。監視リストアプリの設定で作り直してください" if r.status_code == 401 else "受け取る側のエラー"
        return f"送れませんでした({r.status_code}・{why})"
    b = r.json()
    return f"送りました(★{b['stars']}・全部で{b['total']}銘柄){note}"
