import json, os, sys, concurrent.futures as cf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B
# Instrument check: the extractor + comparator on the ground-truth wording of every order (no audio).
orders = B.load_orders()
def run(o):
    e = B.extract(o["spoken_text"])
    c = B.compare(o["locked"], e)
    return o["id"], c["exact"], B.diff_text(c["diffs"]), e
with cf.ThreadPoolExecutor(8) as ex:
    res = list(ex.map(run, orders))
for r in res:
    print(r[0], r[1], r[2], "" if r[1] else json.dumps(r[3]))
print("exact", sum(r[1] for r in res), "/", len(res), B.usage_snapshot())
