"""Calib-only severity sweep: how exact are originals vs the calib run's chosen rewrites at other SNRs?
Uses probe-style seeds (never the held-out fixture seeds)."""
import json, os, sys, glob, concurrent.futures as cf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

run = sys.argv[1]
levels = [("bad_line", s) for s in (4, 8, 12)] + [("cafe", s) for s in (-2, 1)]
summ = json.load(open(os.path.join(B.DATA, "gate", run, "summary.json")))
orders = {o["id"]: o for o in B.load_orders()}
jobs = []
for r in summ["rows"]:
    o = orders[r["id"]]
    rew = os.path.join(B.DATA, "audio", "%s_%s_a%d.wav" % (run, r["id"], r["chosen_attempt"]))
    srcs = {"orig": os.path.join(B.FIX, "clean", r["id"] + ".wav"), "rew": rew}
    ref = B.stats(srcs["orig"])["duration_s"]
    for cond, snr in levels:
        for k in range(2):
            for who, p in srcs.items():
                jobs.append((r["id"], who, p, cond, snr, k, ref))

def one(j):
    oid, who, p, cond, snr, k, ref = j
    out = os.path.join(B.DATA, "tmp", "sw_%s_%s_%s_%s_%d.wav" % (oid, who, cond, snr, k))
    B.degrade(p, cond, B.seed_of(oid, cond, "sweep", str(k)), out, ref_duration=ref, snr=snr)
    r = B.listen(out, orders[oid]["locked"])
    os.remove(out)
    return dict(id=oid, who=who, cond=cond, snr=snr, k=k, exact=r["exact"], flips=r["neg_flips"],
                omitted=r["neg_omitted"], transcript=r["transcript"])

with cf.ThreadPoolExecutor(12) as ex:
    res = list(ex.map(one, jobs))
agg = {}
for r in res:
    key = "%s@%sdB" % (r["cond"], r["snr"])
    a = agg.setdefault(key, {"orig": [0, 0, 0], "rew": [0, 0, 0]})
    a[r["who"]][0] += r["exact"]; a[r["who"]][1] += 1; a[r["who"]][2] += r["flips"]
for k, v in agg.items():
    print(k, "orig exact %d/%d flips %d" % tuple(v["orig"]), "| rew exact %d/%d flips %d" % tuple(v["rew"]))
for r in res:
    if r["cond"] == "bad_line" and r["snr"] == 8 and r["k"] == 0:
        print(r["id"], r["who"], r["exact"], r["transcript"])
print(B.usage_snapshot())
json.dump(res, open(os.path.join(B.DATA, "sweep_%s.json" % run), "w"), indent=1)
