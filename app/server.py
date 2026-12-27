"""Bad Line web service: paste an order, watch the agent rewrite it until it survives a bad line.

Stdlib only. Run on the Sprite:  python3 app/server.py   (listens on :8080, the Sprite URL's default port)
"""
import concurrent.futures as cf, http.server, json, os, re, sys, tempfile, threading, time, uuid
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

PORT = int(os.environ.get("PORT", "8080"))
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
HISTORY = os.path.join(B.DATA, "history.jsonl")
WEB_LOG = os.path.join(B.DATA, "web_attempts.jsonl")
QUOTA = os.path.join(B.DATA, "quota.json")
DAILY_CAP = int(os.environ.get("BADLINE_DAILY_CAP", "60"))
MAX_CHARS = 280
VOICES = ["george", "sarah", "brian", "lily"]

POOL = cf.ThreadPoolExecutor(16)
JOBS = {}
JOBS_LOCK = threading.Lock()
RUN_SLOT = threading.Semaphore(1)       # one order at a time keeps spend and load predictable
_qlock = threading.Lock()


def take_quota():
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with _qlock:
        q = {}
        if os.path.exists(QUOTA):
            try:
                q = json.load(open(QUOTA))
            except Exception:
                q = {}
        if q.get("day") != day:
            q = {"day": day, "runs": 0}
        if q["runs"] >= DAILY_CAP:
            return False
        q["runs"] += 1
        json.dump(q, open(QUOTA, "w"))
        return True


def read_history(limit=None):
    if not os.path.exists(HISTORY):
        return []
    rows = [json.loads(l) for l in open(HISTORY) if l.strip()]
    return rows[-limit:] if limit else rows


def voice_stats():
    st = {}
    for h in read_history():
        v = st.setdefault(h["voice"], dict(runs=0, checks=0, original_exact=0, rewrite_exact=0,
                                           original_flips=0, rewrite_flips=0, original_failed_fields={}))
        v["runs"] += 1
        for c in B.CONDITIONS:
            o, r = h["check"]["original"].get(c), h["check"]["rewrite"].get(c)
            if not o:
                continue
            v["checks"] += 1
            v["original_exact"] += int(o["exact"])
            v["original_flips"] += o["neg_flips"]
            for f in o["fields_failed"]:
                v["original_failed_fields"][f] = v["original_failed_fields"].get(f, 0) + 1
            if r:
                v["rewrite_exact"] += int(r["exact"])
                v["rewrite_flips"] += r["neg_flips"]
    return st


def _brief(r):
    return dict(exact=r["exact"], neg_flips=r["neg_flips"], neg_omitted=r["neg_omitted"], transcript=r["transcript"],
                diffs=r["diffs"], fields_failed=sorted({d["field"] for d in r["diffs"]}), audio=r.get("audio"))


def run_job(jid, text, voice, locked):
    job = JOBS[jid]

    def emit(ev):
        ev = dict(ev)
        with JOBS_LOCK:
            job["events"].append(ev)

    try:
        with RUN_SLOT:
            t0 = time.time()
            emit(dict(stage="tts_original", t=0.0, text=text, voice=voice))
            mp3, _ = B.tts(text, voice)
            wav = os.path.join(B.DATA, "audio", "web_%s_orig.wav" % jid)
            with tempfile.TemporaryDirectory(dir=os.path.join(B.DATA, "tmp")) as td:
                B.decode_norm(mp3, wav, td)
            emit(dict(stage="original_audio", t=round(time.time() - t0, 2), audio=os.path.relpath(wav, B.DATA)))
            order = {"id": jid, "spoken_text": text, "locked": locked, "voice": voice}
            res = B.run_agent(order, wav, "web", WEB_LOG, POOL, on_event=emit)
            # final check: fresh seeds the agent never probed with, same for original and rewrite
            check = {"original": {}, "rewrite": {}}
            jobs = [("original", wav)] + ([("rewrite", os.path.join(B.DATA, res["chosen"]["audio"]))] if res["chosen"] else [])

            def one(args):
                who, src, c = args
                out = os.path.join(B.DATA, "audio", "web_%s_check_%s_%s.wav" % (jid, who, c))
                B.degrade(src, c, B.seed_of(jid, c, "check"), out, ref_duration=res["ref_duration_s"])
                r = B.listen(out, locked)
                r["audio"] = os.path.relpath(out, B.DATA)
                return who, c, r
            for who, c, r in POOL.map(one, [(w, s, c) for w, s in jobs for c in B.CONDITIONS]):
                check[who][c] = _brief(r)
            emit(dict(stage="final_check", t=round(time.time() - t0, 2), check=check,
                      script=res["chosen"] and res["chosen"]["script"], accepted=res["accepted"]))
            h = dict(id=jid, ts=round(time.time(), 1), text=text, voice=voice, locked=locked,
                     script=res["chosen"] and res["chosen"]["script"], accepted=res["accepted"],
                     attempts=len(res["attempts"]), first_result_s=res["first_result_s"],
                     total_s=round(time.time() - t0, 2), check=check)
            with open(HISTORY, "a") as f:
                f.write(json.dumps(h) + "\n")
    except Exception as e:
        emit(dict(stage="error", error=str(e)[:300]))
    finally:
        with JOBS_LOCK:
            job["done"] = True


def valid_locked(lk):
    if not isinstance(lk, dict) or not isinstance(lk.get("items"), list) or not lk["items"] or len(lk["items"]) > 6:
        return False
    for it in lk["items"]:
        if not isinstance(it, dict) or not isinstance(it.get("item"), str) or not it["item"].strip():
            return False
        if not isinstance(it.get("quantity"), int) or not 0 < it["quantity"] < 1000:
            return False
        for k in ("modifiers", "negations"):
            if not isinstance(it.get(k, []), list):
                return False
            it.setdefault(k, [])
        it.setdefault("size", None)
        it.setdefault("milk", None)
    return True


class H(http.server.BaseHTTPRequestHandler):
    server_version = "badline"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype="application/json", extra=None):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20000:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        p = self.path.split("?")[0]
        q = dict(x.split("=", 1) for x in self.path.split("?", 1)[1].split("&") if "=" in x) if "?" in self.path else {}
        if p in ("/", "/index.html"):
            return self._send(200, open(os.path.join(STATIC, "index.html"), "rb").read(), "text/html; charset=utf-8")
        if p == "/api/examples":
            return self._send(200, [dict(id=o["id"], voice=o["voice"], text=o["spoken_text"], locked=o["locked"])
                                    for o in B.load_orders()])
        if p == "/api/history":
            rows = read_history(30)[::-1]
            return self._send(200, rows)
        if p == "/api/stats":
            return self._send(200, dict(voices=voice_stats(), usage=B.usage_snapshot()))
        m = re.fullmatch(r"/api/job/([a-f0-9]{12})", p)
        if m:
            job = JOBS.get(m.group(1))
            if not job:
                return self._send(404, {"error": "unknown job"})
            since = int(q.get("since", "0") or 0)
            with JOBS_LOCK:
                evs = job["events"][since:]
                done = job["done"]
            return self._send(200, dict(events=evs, next=since + len(evs), done=done))
        m = re.fullmatch(r"/data/audio/([A-Za-z0-9_.\-]+\.wav)", p)
        if m:
            f = os.path.join(B.DATA, "audio", m.group(1))
            if os.path.exists(f):
                return self._send(200, open(f, "rb").read(), "audio/wav", {"Cache-Control": "max-age=86400"})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        p = self.path.split("?")[0]
        try:
            body = self._json()
        except Exception:
            return self._send(400, {"error": "bad json"})
        text = re.sub(r"\s+", " ", str(body.get("text", ""))).strip()
        if p == "/api/parse":
            if not text or len(text) > MAX_CHARS:
                return self._send(400, {"error": "order text must be 1-%d characters" % MAX_CHARS})
            try:
                return self._send(200, {"locked": B.extract(text)})
            except Exception as e:
                return self._send(502, {"error": str(e)[:200]})
        if p == "/api/run":
            voice = body.get("voice") if body.get("voice") in VOICES else VOICES[0]
            locked = body.get("locked")
            if not text or len(text) > MAX_CHARS or not valid_locked(locked):
                return self._send(400, {"error": "need order text (max %d chars) and a locked order with at least one item"
                                                 % MAX_CHARS})
            if not RUN_SLOT.acquire(blocking=False):
                return self._send(429, {"error": "another order is running, try again in a few seconds"})
            RUN_SLOT.release()
            if not take_quota():
                return self._send(429, {"error": "daily run cap reached"})
            jid = uuid.uuid4().hex[:12]
            with JOBS_LOCK:
                JOBS[jid] = {"events": [], "done": False}
            threading.Thread(target=run_job, args=(jid, text, voice, locked), daemon=True).start()
            return self._send(200, {"job": jid})
        return self._send(404, {"error": "not found"})


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H)
    print("bad line listening on :%d" % PORT, flush=True)
    srv.serve_forever()
