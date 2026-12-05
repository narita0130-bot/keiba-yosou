#!/usr/bin/env python3
"""netkeiba の公開オッズを取得して、印付きの一覧を出力する。

使い方:
  # その日の開催・レースID一覧
  python3 scripts/fetch_odds.py races --date 20260808

  # 1レースの出馬表＋単勝/複勝（印を付けると先頭にまとめて表示）
  python3 scripts/fetch_odds.py odds --race 202601010510 --mark 4=◎ --mark 8=◯ --mark 1=▲ --mark 3=☆

  # 組み合わせオッズ（馬連/ワイド/馬単/3連複/3連単）
  python3 scripts/fetch_odds.py combo --race 202601010510 --bet 馬単:4>8 --bet 3連複:3-4-8 --bet 3連単:4>8>1
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
JST = timezone(timedelta(hours=9))

# netkeiba の api_get_jra_odds.html の type 番号
TYPE_TAN_FUKU = 1   # レスポンス内 "1"=単勝, "2"=複勝
TYPE_UMAREN = 4
TYPE_WIDE = 5       # [下限, 上限, 人気]
TYPE_UMATAN = 6     # 着順あり
TYPE_SANRENPUKU = 7
TYPE_SANRENTAN = 8  # 着順あり

BET_TYPES = {
    # 単勝はレスポンス内の "1" が単勝なので type と応答キーが一致する
    "単勝": (TYPE_TAN_FUKU, False),
    "馬連": (TYPE_UMAREN, False),
    "ワイド": (TYPE_WIDE, False),
    "馬単": (TYPE_UMATAN, True),
    "3連複": (TYPE_SANRENPUKU, False),
    "3連単": (TYPE_SANRENTAN, True),
}

JYO = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
       "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
# 地方（nar.netkeiba.com）の場コード。race_id の場コードが 11 以上なら地方で、
# race_info / odds_api は nar.py に回す（2026-11-02、JBC用に追加）。
NAR_JYO = {"30": "門別", "31": "北見", "32": "岩見沢", "33": "帯広", "34": "旭川", "35": "盛岡",
           "36": "水沢", "37": "上山", "38": "三条", "39": "足利", "40": "宇都宮", "41": "高崎",
           "42": "浦和", "43": "船橋", "44": "大井", "45": "川崎", "46": "金沢", "47": "笠松",
           "48": "名古屋", "49": "紀三井寺", "50": "園田", "51": "姫路", "52": "益田", "53": "福山",
           "54": "高知", "55": "佐賀", "56": "荒尾", "57": "中津", "65": "帯広"}
JYO.update(NAR_JYO)


def is_nar(race_id):
    return int(race_id[4:6]) > 10


def today_jst():
    return datetime.now(JST).strftime("%Y%m%d")


# netkeiba は正常なリクエストにも散発的に 400 を返す。1鞍ぶん取る間に
# 何度も叩くので、ここで吸収しないとパイプライン全体が途中で落ちる。
RETRY_CODES = (400, 429, 500, 502, 503, 504)
RETRIES = 6
# netkeiba は短時間に叩きすぎると 400 を返す。1.5秒刻みでは足りず、
# 朝のまとめ取得で取りこぼした（9/19）。2秒から倍々で計62秒まで粘る。


# ブラウザで取ったページ（scripts/browser_dump.py が作るJSを、たかひろさんのPCのブラウザで実行して
# 保存したファイル）を先に見る。2026-12-05、netkeiba がこの実行環境（米国のクラウド）からの
# 接続を CloudFront で 403 にするようになったための代替経路。
#   NETKEIBA_DUMP=ファイル[:ファイル...]  … 後ろのファイルほど優先（新しいオッズを後に並べる）
#   NETKEIBA_OFFLINE=1                    … ファイルに無いURLは取りに行かず止める（推測で埋めない）
_DUMP = None


def _dump():
    global _DUMP
    if _DUMP is None:
        _DUMP = {}
        for p in filter(None, os.environ.get("NETKEIBA_DUMP", "").split(os.pathsep)):
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
            _DUMP.update(d.get("pages", {}))
    return _DUMP


def _get(url, referer=None):
    pages = _dump()
    if url in pages:
        return pages[url].encode("utf-8")
    if os.environ.get("NETKEIBA_OFFLINE") == "1":
        raise SystemExit(f"{url} はブラウザ取得のファイルに無い（NETKEIBA_OFFLINE=1 のため取りに行かない）。"
                         "オッズや馬番を推測で埋めないこと。")
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    last = None
    for i in range(RETRIES):
        try:
            return urllib.request.urlopen(req, timeout=30).read()
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 407):
                raise SystemExit(
                    f"{url} が HTTP {exc.code}。実行環境の egress 許可ドメインに "
                    "race.netkeiba.com が入っていない可能性がある。"
                    "オッズの数値は絶対に推測しないこと。"
                ) from exc
            if exc.code not in RETRY_CODES or i == RETRIES - 1:
                raise SystemExit(f"{url} が HTTP {exc.code} を返した（{i+1}回試行）") from exc
            last = exc
        except urllib.error.URLError as exc:
            if i == RETRIES - 1:
                raise SystemExit(f"{url} への接続に失敗: {exc.reason}") from exc
            last = exc
        except (TimeoutError, ConnectionError, OSError) as exc:
            # 接続後の read() でのタイムアウトは URLError に包まれず素の TimeoutError で
            # 飛んでくる。拾わないと一括処理全体が落ちる（2025-08の収集停止、
            # 2026-09-24のLogic払戻取得停止はどちらもこれ）。再試行の対象にする。
            if i == RETRIES - 1:
                raise SystemExit(f"{url} の読み込みが失敗: {exc}") from exc
            last = exc
        time.sleep(2 * 2 ** i)
    raise SystemExit(f"{url} の取得に失敗: {last}")


def _strip(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html or "")).replace("&nbsp;", " ").strip()


def list_races(date):
    """開催日の全レースの race_id を返す。

    発走済みのレースは一覧のリンクが shutuba.html から result.html に変わるため、
    開催中の日を扱うときに取りこぼさないよう両方を拾う。
    """
    body = _get(f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={date}").decode("utf-8", "replace")
    ids = re.findall(r"(?:shutuba|result)\.html\?race_id=(\d+)", body)
    return sorted(set(ids))


def kaisai_prefixes(date):
    """その日の開催から {競馬場名: race_idの先頭10桁} を返す。

    race_id は 年4+場2+回次2+日目2+R2。回次・日目は同じ開催なら全レース共通なので、
    先頭10桁さえ分かれば「中山9R」から race_id を組める。予想記事が
    「競馬場,レース番号」でしかレースを指さないとき（Logic@競馬など）に使う。

      date: "2026-09-20" か "20260920"
    """
    d = date.replace("-", "")
    html = _get(f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={d}").decode("utf-8", "replace")
    pre = {}
    for rid in sorted(set(re.findall(r"race_id=(\d{12})", html))):
        v = JYO.get(rid[4:6])
        if v:
            pre[v] = rid[:10]
    # 地方（JBCなど）。地方の race_id は 年4+場2+月日4+R2 なので、先頭10桁+R で組める点は同じ
    try:
        nhtml = _get(f"https://nar.netkeiba.com/top/race_list_sub.html?kaisai_date={d}").decode("utf-8", "replace")
        for rid in sorted(set(re.findall(r"race_id=(\d{12})", nhtml))):
            v = NAR_JYO.get(rid[4:6])
            if v and v not in pre:
                pre[v] = rid[:10]
    except SystemExit:
        pass
    if not pre:
        sys.exit(f"{date} の開催一覧から race_id を取得できなかった。開催日か確認すること。")
    return pre


def race_info(race_id):
    """出馬表から レース名・条件・出走各馬（枠/馬番/馬名/性齢/斤量/騎手/厩舎）を取得する。"""
    if is_nar(race_id):
        import nar
        return nar.race_info(race_id)
    html = _get(f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}").decode("utf-8", "replace")
    name = re.search(r'class="RaceName"[^>]*>\s*([^<\n]+)', html)
    d1 = re.search(r'RaceData01">(.*?)</div>', html, re.S)
    d2 = re.search(r'RaceData02">(.*?)</div>', html, re.S)
    horses, rows = {}, []
    draw_confirmed = True
    for trn, row in re.findall(r'<tr class="HorseList" id="tr_(\d+)">(.*?)</tr>', html, re.S):
        num = re.search(r'Umaban\d*[^>]*>\s*(\d+)', row)
        horse = re.search(r'class="HorseName"><a[^>]*title="([^"]+)"', row)
        if not horse:
            continue
        # 枠順確定前は 枠・馬番 が空欄で、行は五十音順に並ぶ。この場合は
        # tr_N（＝オッズAPIのキーと一致する並び順の番号）を代わりの識別子にする。
        umaban = int(num.group(1)) if num else None
        if umaban is None:
            draw_confirmed = False
        key = umaban if umaban is not None else int(trn)
        horses[key] = horse.group(1)

        def cell(pattern):
            m = re.search(pattern, row, re.S)
            return _strip(m.group(1)) if m else ""

        rows.append({
            "umaban": key,
            "index": int(trn),
            "name": horse.group(1),
            "waku": cell(r'<td class="Waku\d* [^"]*">(.*?)</td>'),
            "barei": cell(r'<td class="Barei[^"]*">(.*?)</td>'),
            # 斤量は class を持たない Txt_C セル。性齢セルの直後に来る。
            "kinryo": cell(r'<td class="Barei[^"]*">.*?</td>\s*<td class="Txt_C">(.*?)</td>'),
            "jockey": cell(r'<td class="Jockey">(.*?)</td>'),
            "trainer": cell(r'<td class="Trainer">(.*?)</td>'),
        })
    return {
        "race_id": race_id,
        "name": (name.group(1).strip() if name else ""),
        "condition": _strip(d1.group(1) if d1 else "").replace("--> ", ""),
        "class": _strip(d2.group(1) if d2 else ""),
        "horses": horses,
        "rows": rows,
        "draw_confirmed": draw_confirmed,
    }


def odds_api(race_id, type_):
    if is_nar(race_id):
        import nar
        return nar.odds_api(race_id, type_)
    url = (f"https://race.netkeiba.com/api/api_get_jra_odds.html"
           f"?type={type_}&race_id={race_id}&action=init")
    res = json.loads(_get(url, referer=f"https://race.netkeiba.com/odds/index.html?race_id={race_id}").decode())
    if res.get("status") == "NG":
        raise SystemExit(f"オッズ未発売または取得不可 (race_id={race_id}, type={type_}): {res.get('reason')}")
    return res["data"]


def cmd_races(args):
    date = args.date or today_jst()
    ids = list_races(date)
    if not ids:
        raise SystemExit(f"{date} の開催が見つかりません（非開催日の可能性）")
    print(f"# {date} の対象レース: {len(ids)}件")
    for rid in ids:
        print(f"{rid}  {JYO.get(rid[4:6], rid[4:6])}{int(rid[10:12])}R")


def cmd_odds(args):
    info = race_info(args.race)
    data = odds_api(args.race, TYPE_TAN_FUKU)
    tan, fuku = data["odds"]["1"], data["odds"]["2"]
    marks = dict(m.split("=", 1) for m in args.mark)
    marks = {int(k): v for k, v in marks.items()}

    print(f"# {JYO.get(args.race[4:6], '')}{int(args.race[10:12])}R {info['name']}")
    print(f"{info['condition']} / {info['class']}")
    print(f"オッズ確定時刻: {data['official_datetime']}\n")

    def line(num):
        t, f = tan[f"{num:02d}"], fuku[f"{num:02d}"]
        mark = marks.get(num, "")
        return f"| {mark} | {num} {info['horses'].get(num, '?')} | {t[0]} | {t[2]} | {f[0]}-{f[1]} |"

    header = "| 印 | 馬番・馬名 | 単勝 | 人気 | 複勝 |\n|---|---|---|---|---|"
    if marks:
        print("## 印")
        print(header)
        for num in marks:
            print(line(num))
        print()
    print("## 全頭（人気順）")
    print(header)
    for num in sorted(tan, key=lambda k: int(tan[k][2])):
        print(line(int(num)))


def _key(bet_type, legs):
    """買い目文字列 -> API のキー。着順なしの式別は昇順に正規化する。"""
    type_, ordered = BET_TYPES[bet_type]
    nums = [int(n) for n in re.split(r"[>\-]", legs)]
    if not ordered:
        nums = sorted(nums)
    return type_, "".join(f"{n:02d}" for n in nums)


def cmd_combo(args):
    info = race_info(args.race)
    print(f"# {JYO.get(args.race[4:6], '')}{int(args.race[10:12])}R {info['name']}\n")
    print("| 買い目 | オッズ | 人気 |")
    print("|---|---|---|")
    cache = {}
    stamp = None
    for bet in args.bet:
        bet_type, legs = bet.split(":", 1)
        if bet_type not in BET_TYPES:
            raise SystemExit(f"未対応の式別: {bet_type} (対応: {', '.join(BET_TYPES)})")
        type_, key = _key(bet_type, legs)
        if type_ not in cache:
            cache[type_] = odds_api(args.race, type_)
            stamp = cache[type_]["official_datetime"]
            time.sleep(1)
        row = cache[type_]["odds"][str(type_)].get(key)
        names = "-".join(info["horses"].get(int(key[i:i + 2]), "?") for i in range(0, len(key), 2))
        if row:
            print(f"| {bet_type} {legs} ({names}) | {row[0]} | {row[2]} |")
        else:
            print(f"| {bet_type} {legs} ({names}) | 取得不可 | - |")
    if stamp:
        print(f"\nオッズ確定時刻: {stamp}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    p_races = sub.add_parser("races", help="開催日の race_id 一覧")
    p_races.add_argument("--date", help="YYYYMMDD（既定: 本日JST）")
    p_races.set_defaults(func=cmd_races)

    p_odds = sub.add_parser("odds", help="単勝・複勝オッズ")
    p_odds.add_argument("--race", required=True)
    p_odds.add_argument("--mark", action="append", default=[], metavar="馬番=印")
    p_odds.set_defaults(func=cmd_odds)

    p_combo = sub.add_parser("combo", help="組み合わせオッズ")
    p_combo.add_argument("--race", required=True)
    p_combo.add_argument("--bet", action="append", required=True, metavar="式別:買い目",
                         help="例) 馬単:4>8 / 3連複:3-4-8 / 3連単:4>8>1")
    p_combo.set_defaults(func=cmd_combo)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
