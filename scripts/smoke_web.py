import json, time, urllib.request
B = "http://127.0.0.1:8080"
def get(p):
    return json.loads(urllib.request.urlopen(B + p, timeout=30).read())
def post(p, body):
    r = urllib.request.Request(B + p, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read())
html = urllib.request.urlopen(B + "/", timeout=10).read()
print("index bytes", len(html))
text = "Hey, can I get three small cortados with oat milk, and no sugar in any of them, to go please."
t0 = time.time()
lk = post("/api/parse", {"text": text})["locked"]
print("parse", round(time.time() - t0, 1), json.dumps(lk))
job = post("/api/run", {"text": text, "voice": "sarah", "locked": lk})["job"]
nxt, done = 0, False
while not done:
    time.sleep(1)
    j = get("/api/job/%s?since=%d" % (job, nxt))
    nxt, done = j["next"], j["done"]
    for ev in j["events"]:
        s = ev["stage"]
        extra = ""
        if s == "attempt":
            extra = "%d/%d probes exact | %s" % (ev["probes_exact"], ev["probes_total"], ev["script"][:120])
        elif s == "original_probe":
            extra = "%d probes exact" % ev["probes_exact"]
        elif s == "rewrite_rejected":
            extra = str(ev["guard"])
        elif s == "final_check":
            c = ev["check"]
            extra = json.dumps({w: {k: v["exact"] for k, v in c[w].items()} for w in c})
        elif s == "error":
            extra = ev["error"]
        print("%6.1fs %-16s %s" % (time.time() - t0, s, extra), flush=True)
a = [e for e in get("/api/history")][0]
print("history", a["id"], a["accepted"], a["first_result_s"])
st = get("/api/stats")
print("stats", json.dumps(st["voices"]))
au = "/data/audio/web_%s_orig.wav" % job
print("audio", urllib.request.urlopen(B + au, timeout=10).headers.get("Content-Type"))
