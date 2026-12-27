import json, os, sys, time, concurrent.futures as cf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

out = {}
orders = B.load_orders()

# (a) reproduce fixture noisy files with our degrade()
def repro(o, cond):
    clean = os.path.join(B.FIX, "clean", o["id"] + ".wav")
    dst = os.path.join(B.DATA, "tmp", "repro_%s_%s.wav" % (o["id"], cond))
    B.degrade(clean, cond, B.heldout_seed(o["id"], cond), dst)
    a, _ = B.read_wav(dst)
    b, _ = B.read_wav(os.path.join(B.FIX, cond, "%s_%s.wav" % (o["id"], cond)))
    n = min(len(a), len(b))
    md = max(abs(a[i] - b[i]) for i in range(n))
    num = sum(float(a[i]) * b[i] for i in range(n))
    den = (sum(float(x) * x for x in a[:n]) * sum(float(x) * x for x in b[:n])) ** 0.5
    os.remove(dst)
    return dict(id=o["id"], cond=cond, len_a=len(a), len_b=len(b), max_abs_diff=md, corr=round(num / den, 6))

t0 = time.time()
with cf.ThreadPoolExecutor(8) as ex:
    rep = list(ex.map(lambda a: repro(*a), [(o, c) for o in orders for c in B.CONDITIONS]))
out["repro"] = rep
out["repro_s"] = round(time.time() - t0, 1)
print("repro", out["repro_s"], [(r["id"], r["cond"], r["max_abs_diff"], r["corr"]) for r in rep], flush=True)

# (b) STT of clean calib, extraction with candidate models
models = sys.argv[1:] or ["google/gemini-4-hydrogen", "deepseek/deepseek-v4.1-flash-1214", "qwen/qwen4-35b-a3b",
                          "mistralai/mistral-5-flash"]
calib = [o for o in orders if o["split"] == "calib"]
with cf.ThreadPoolExecutor(8) as ex:
    trs = list(ex.map(lambda o: B.stt(os.path.join(B.FIX, "clean", o["id"] + ".wav")), calib))
out["models"] = {}
for m in models:
    B.EXTRACT_MODEL = m
    rows = []
    def run(i):
        o = calib[i]
        t = time.time()
        try:
            e = B.extract(trs[i][0])
            c = B.compare(o["locked"], e)
            return dict(id=o["id"], transcript=trs[i][0], lat=round(time.time() - t, 2), exact=c["exact"],
                        diffs=B.diff_text(c["diffs"]), extracted=e)
        except Exception as ex2:
            return dict(id=o["id"], error=repr(ex2)[:300], lat=round(time.time() - t, 2))
    with cf.ThreadPoolExecutor(6) as ex:
        rows = list(ex.map(run, range(len(calib))))
    out["models"][m] = rows
    print(m, "exact", sum(r.get("exact", False) for r in rows), "/", len(rows),
          "lat", [r["lat"] for r in rows], [r.get("error") or r.get("diffs") for r in rows], flush=True)
out["usage"] = B.usage_snapshot()
print("usage", out["usage"])
json.dump(out, open(os.path.join(B.DATA, "test1.json"), "w"), indent=1)
