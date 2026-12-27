"""Build fixtures/v2: the pre-registered held-out levels (cafe 1 dB, bad_line 8 dB), same chain and seeds as v1."""
import json, os, sys, concurrent.futures as cf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

V2 = os.path.join(B.FIX, "v2")
orders = B.load_orders()
jobs = [(o, c) for o in orders for c in B.CONDITIONS]


def one(j):
    o, c = j
    os.makedirs(os.path.join(V2, c), exist_ok=True)
    out = os.path.join(V2, c, "%s_%s.wav" % (o["id"], c))
    meta = B.degrade(os.path.join(B.FIX, "clean", o["id"] + ".wav"), c, B.heldout_seed(o["id"], c), out)
    s = B.stats(out)
    meta.update(file=os.path.relpath(out, B.FIX), order_id=o["id"], split=o["split"],
                peak_dbfs=s["peak_dbfs"], rms_dbfs=s["rms_dbfs"], clipped_samples=s["clipped_samples"])
    return meta


with cf.ThreadPoolExecutor(8) as ex:
    files = list(ex.map(one, jobs))
json.dump({"note": "v2 held-out levels, pre-registered in results/PREREG.md; chain and seeds identical to v1",
           "cafe_snr_db": B.CAFE_SNR, "bad_line_snr_db": B.BADLINE_SNR, "files": files},
          open(os.path.join(V2, "manifest.json"), "w"), indent=1)
print(len(files), "files;", "max peak", max(f["peak_dbfs"] for f in files), "clips", sum(f["clipped_samples"] for f in files))
