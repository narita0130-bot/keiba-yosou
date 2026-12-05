"""orders.json を1レースずつ build_bets_csv に通して結合する（netkeiba の400対策）。"""
import csv, json, subprocess, sys, time, os
D = sys.argv[1]; S = "/tmp/claude-0/-home-user-ika-tensuhyo-r8/30549f72-b78e-5602-85dc-603e8682d1ff/scratchpad"
R = "/home/user/keiba-yosou"
d = json.load(open(f"{R}/data/{D}.all.orders.json"))
OUT = f"{S}/bets_{D}"; os.makedirs(OUT, exist_ok=True)
order = sys.argv[2:] or [r["race_id"] for r in d["races"]]
env = dict(os.environ, PYTHONPATH=f"{S}/pylib")
for rid in order:
    out = f"{OUT}/{rid}.bets.csv"
    if os.path.exists(out): print(rid, "skip(exists)"); continue
    one = dict(d, races=[r for r in d["races"] if r["race_id"] == rid])
    of = f"{OUT}/{rid}.orders.json"; json.dump(one, open(of, "w"), ensure_ascii=False)
    for attempt in range(3):
        p = subprocess.run([sys.executable, "scripts/build_bets_csv.py", "--orders", of, "--ev", f"data/{D}.all.ev.json", "--out", out],
                           cwd=R, env=env, capture_output=True, text=True)
        if p.returncode == 0: print(rid, "ok", p.stdout.strip().splitlines()[-1][:80], flush=True); break
        print(rid, "fail", attempt, (p.stdout + p.stderr).strip().splitlines()[-1][:120], flush=True)
        if os.path.exists(out): os.remove(out)
        time.sleep(20)
    time.sleep(3)

# 1レースずつ作った買い目を発走順に結合して data/<日付>.all.bets.csv に書く
import glob
rows = []
for f in glob.glob(f"{OUT}/*.bets.csv"):
    rows += list(csv.DictReader(open(f, encoding="utf-8-sig")))
if rows:
    rows.sort(key=lambda r: (r["post_time"], r["race_id"]))
    with open(f"{R}/data/{D}.all.bets.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    print(f"wrote data/{D}.all.bets.csv  {len(rows)}点 / {len({r['race_id'] for r in rows})}レース")
