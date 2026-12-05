#!/usr/bin/env python3
"""netkeiba のページをユーザーのPCのブラウザで取ってもらうためのJSを作る。

2026-12-05 から、netkeiba がこの実行環境（米国のクラウド）からの接続を CloudFront で 403 に
するようになった。日本の家庭回線のブラウザからは見られるので、そこで必要なページだけを
順番に取ってファイルに保存してもらい、こちらは fetch_odds の NETKEIBA_DUMP でそれを読む。
ブロックをすり抜ける細工（UAの偽装や別経路）はしない。

  # 朝：出馬表＋オッズ（単勝・馬連・馬単・3連複）
  python3 scripts/browser_dump.py --date 2026-12-05 --mode entries --races 中京6,中京7,中山7 > dump.js
  # 夜：結果ページ（払戻・着順）
  python3 scripts/browser_dump.py --date 2026-12-05 --mode results > dump.js

  ユーザーは race.netkeiba.com のページ（レース一覧など）を開き、DevTools のコンソールに
  dump.js を貼って実行する。netkeiba_<日付>_<mode>_<時刻>.json がダウンロードされるので、
  それをチャットに送ってもらう。読むとき：

  NETKEIBA_DUMP=<受け取ったjson> NETKEIBA_OFFLINE=1 python3 scripts/...（いつもどおり）

URL は fetch_odds / fetch_result が取りに行くものと一字一句同じにしてある（キーが一致しないと読めない）。
1件ずつ GAP ミリ秒あけて取る。まとめて同時に叩かない（相手の回線まで止められないように）。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_odds import JYO  # noqa: E402

NAME_TO_CODE = {v: k for k, v in JYO.items() if int(k) <= 10}   # 中央の10場だけ

JS = r"""// netkeiba ブラウザ取得 __DATE__ __MODE__（scripts/browser_dump.py が作成）
// race.netkeiba.com のページ（レース一覧など）を開いて、DevTools のコンソールに貼って Enter
(async()=>{
const DATE='__DATE__', MODE='__MODE__', WANT=__WANT__, TYPES=__TYPES__, GAP=__GAP__;
if(location.hostname!=='race.netkeiba.com'){ console.error('race.netkeiba.com のページで実行してください'); return; }
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const pages={}, errors=[];
async function get(url){
  try{
    const r=await fetch(url);
    if(!r.ok){ errors.push(url+' '+r.status); }
    else { pages[url]=await r.text(); }
  }catch(e){ errors.push(url+' '+e); }
  await sleep(GAP);
}
await get(`https://race.netkeiba.com/top/race_list_sub.html?kaisai_date=${DATE}`);
const list=pages[`https://race.netkeiba.com/top/race_list_sub.html?kaisai_date=${DATE}`]||'';
let ids=[...new Set([...list.matchAll(/(?:shutuba|result)\.html\?race_id=(\d{12})/g)].map(m=>m[1]))].sort();
if(WANT) ids=ids.filter(id=>(WANT[id.slice(4,6)]||[]).includes(+id.slice(10,12)));
console.log(ids.length+'レースを取ります');
for(const id of ids){
  if(MODE==='entries'){
    await get(`https://race.netkeiba.com/race/shutuba.html?race_id=${id}`);
    for(const t of TYPES) await get(`https://race.netkeiba.com/api/api_get_jra_odds.html?type=${t}&race_id=${id}&action=init`);
  }else{
    await get(`https://race.netkeiba.com/race/result.html?race_id=${id}`);
  }
  console.log(id+' 取得');
}
const body=JSON.stringify({meta:{date:DATE,mode:MODE,fetched_at:new Date().toISOString(),ids,errors},pages});
const a=document.createElement('a');
a.href=URL.createObjectURL(new Blob([body],{type:'application/json'}));
a.download=`netkeiba_${DATE}_${MODE}_${new Date().toTimeString().slice(0,5).replace(':','')}.json`;
document.body.appendChild(a); a.click(); a.remove();
console.log(`${ids.length}レース・${Object.keys(pages).length}ページを保存しました`+(errors.length?`（取れなかったもの ${errors.length}件）`:''));
})();
"""


def parse_races(spec):
    """'中京6,中京7,中山11' → {'07': [6, 7], '06': [11]}"""
    want = {}
    for tok in filter(None, (t.strip() for t in spec.split(","))):
        name, rno = tok.rstrip("R")[:2], tok.rstrip("R")[2:]
        if name not in NAME_TO_CODE or not rno.isdigit():
            raise SystemExit(f"--races の書き方が分からない: {tok}（例: 中京6,中山11）")
        want.setdefault(NAME_TO_CODE[name], []).append(int(rno))
    return want


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="2026-12-05 か 20261205")
    ap.add_argument("--mode", choices=["entries", "results"], default="entries")
    ap.add_argument("--races", default="", help="対象を絞る（例: 中京6,中京7,中山11）。省略で全レース")
    ap.add_argument("--types", default="1,4,6,7", help="entries で取るオッズの種類（1=単複 4=馬連 5=ワイド 6=馬単 7=3連複 8=3連単）")
    ap.add_argument("--gap", type=int, default=800, help="1件ごとの間隔（ミリ秒）")
    args = ap.parse_args()
    date = args.date.replace("-", "")
    want = parse_races(args.races) if args.races else None
    js = (JS.replace("__DATE__", date).replace("__MODE__", args.mode)
            .replace("__WANT__", json.dumps(want) if want else "null")
            .replace("__TYPES__", json.dumps([int(t) for t in args.types.split(",") if t.strip()]))
            .replace("__GAP__", str(max(args.gap, 500))))
    sys.stdout.write(js)


if __name__ == "__main__":
    main()
