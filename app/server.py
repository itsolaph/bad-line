"""Bad Line web service: paste an order, watch the agent rewrite it for a bad line (up to 3 tries).

Stdlib only. Run on the Sprite:  python3 app/server.py   (listens on :8080, the Sprite URL's default port)
"""
import concurrent.futures as cf, http.server, json, os, re, sys, tempfile, threading, time, traceback, uuid
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent"))
import badline as B

PORT = int(os.environ.get("PORT", "8080"))
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
HISTORY = os.path.join(B.DATA, "history.jsonl")
WEB_LOG = os.path.join(B.DATA, "web_attempts.jsonl")
QUOTA = os.path.join(B.DATA, "quota.json")
DAILY_CAP = int(os.environ.get("BADLINE_DAILY_CAP", "60"))              # full runs per UTC day
PARSE_DAILY_CAP = int(os.environ.get("BADLINE_PARSE_DAILY_CAP", "300"))  # "Lock fields" calls per UTC day
MAX_CHARS = 280
MAX_FIELD_CHARS = 60
MAX_LIST = 8
HISTORY_SHOWN = 50
MAX_JOBS = 50
JOB_TTL_S = 3600
VOICES = ["george", "sarah", "brian", "lily"]

POOL = cf.ThreadPoolExecutor(16)
JOBS = {}
JOBS_LOCK = threading.Lock()
RUN_SLOT = threading.Lock()       # one order at a time keeps spend and load predictable
_qlock = threading.Lock()


def log_err(where):
    sys.stderr.write("[%s] %s\n%s\n" % (time.strftime("%H:%M:%S"), where, traceback.format_exc()))
    sys.stderr.flush()


def take_quota(kind, cap):
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with _qlock:
        q = {}
        if os.path.exists(QUOTA):
            try:
                q = json.load(open(QUOTA))
            except Exception:
                q = {}
        if q.get("day") != day:
            q = {"day": day}
        if q.get(kind, 0) >= cap:
            return False
        q[kind] = q.get(kind, 0) + 1
        json.dump(q, open(QUOTA, "w"))
        return True


def read_history(limit=None):
    if not os.path.exists(HISTORY):
        return []
    rows = []
    for l in open(HISTORY):
        try:
            rows.append(json.loads(l))
        except Exception:
            pass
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


def prune_jobs():
    now = time.time()
    with JOBS_LOCK:
        for jid in [j for j, v in JOBS.items() if v["done"] and now - v["created"] > JOB_TTL_S]:
            del JOBS[jid]
        done = sorted((v["created"], j) for j, v in JOBS.items() if v["done"])
        while len(JOBS) > MAX_JOBS and done:
            del JOBS[done.pop(0)[1]]


def run_job(jid, text, voice, locked):
    """Runs with RUN_SLOT already held by the request handler; releases it when finished."""
    job = JOBS[jid]

    def emit(ev):
        with JOBS_LOCK:
            job["events"].append(dict(ev))

    try:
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
        srcs = [("original", wav)] + ([("rewrite", os.path.join(B.DATA, res["chosen"]["audio"]))] if res["chosen"] else [])

        def one(args):
            who, src, c = args
            out = os.path.join(B.DATA, "audio", "web_%s_check_%s_%s.wav" % (jid, who, c))
            B.degrade(src, c, B.seed_of(jid, c, "check"), out, ref_duration=res["ref_duration_s"])
            r = B.listen(out, locked)
            r["audio"] = os.path.relpath(out, B.DATA)
            return who, c, r
        for who, c, r in POOL.map(one, [(w, s, c) for w, s in srcs for c in B.CONDITIONS]):
            check[who][c] = _brief(r)
        emit(dict(stage="final_check", t=round(time.time() - t0, 2), check=check,
                  script=res["chosen"] and res["chosen"]["script"], accepted=res["accepted"]))
        h = dict(id=jid, ts=round(time.time(), 1), text=text, voice=voice, locked=locked,
                 script=res["chosen"] and res["chosen"]["script"], accepted=res["accepted"],
                 attempts=len(res["attempts"]), first_result_s=res["first_result_s"],
                 total_s=round(time.time() - t0, 2), check=check)
        with open(HISTORY, "a") as f:
            f.write(json.dumps(h) + "\n")
    except Exception:
        log_err("job %s" % jid)
        emit(dict(stage="error", error="Something went wrong on the server while running this order. Try again in a bit."))
    finally:
        with JOBS_LOCK:
            job["done"] = True
        RUN_SLOT.release()


def _short_str(x, allow_none=True):
    if x is None:
        return allow_none
    return isinstance(x, str) and 0 < len(x.strip()) <= MAX_FIELD_CHARS


def valid_locked(lk):
    if not isinstance(lk, dict) or not isinstance(lk.get("items"), list) or not lk["items"] or len(lk["items"]) > 6:
        return False
    for it in lk["items"]:
        if not isinstance(it, dict) or not _short_str(it.get("item"), allow_none=False):
            return False
        q = it.get("quantity")
        if not isinstance(q, int) or isinstance(q, bool) or not 0 < q < 1000:
            return False
        if not _short_str(it.get("size")) or not _short_str(it.get("milk")):
            return False
        for k in ("modifiers", "negations"):
            v = it.setdefault(k, [])
            if not isinstance(v, list) or len(v) > MAX_LIST or not all(_short_str(s, allow_none=False) for s in v):
                return False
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
        extra_headers = extra or {}
        if not any(k.lower() == "cache-control" for k in extra_headers):
            self.send_header("Cache-Control", "no-store")
        for k, v in extra_headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20000:
            raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        p = self.path.split("?")[0]
        q = dict(x.split("=", 1) for x in self.path.split("?", 1)[1].split("&") if "=" in x) if "?" in self.path else {}
        if p in ("/", "/index.html"):
            return self._send(200, open(os.path.join(STATIC, "index.html"), "rb").read(), "text/html; charset=utf-8")
        if p.startswith("/static/"):
            rel = p[len("/static/"):]
            mime_map = {
                "styles.css": "text/css; charset=utf-8",
                "app.js": "application/javascript; charset=utf-8",
                "hero.webp": "image/webp",
                "hero-fluid.webp": "image/webp",
            }
            ctype = mime_map.get(rel)
            if not ctype and re.fullmatch(r"fonts/[A-Za-z0-9_.\-]+\.woff2", rel):
                ctype = "font/woff2"
            if ctype:
                fpath = os.path.join(STATIC, rel)
                if os.path.isfile(fpath):
                    return self._send(200, open(fpath, "rb").read(), ctype, {"Cache-Control": "max-age=86400"})
            return self._send(404, {"error": "not found"})
        if p == "/api/examples":
            return self._send(200, [dict(id=o["id"], voice=o["voice"], text=o["spoken_text"], locked=o["locked"])
                                    for o in B.load_orders()])
        if p == "/api/history":
            return self._send(200, read_history(HISTORY_SHOWN)[::-1])
        if p == "/api/stats":
            return self._send(200, dict(voices=voice_stats()))
        m = re.fullmatch(r"/api/job/([a-f0-9]{12})", p)
        if m:
            job = JOBS.get(m.group(1))
            if not job:
                return self._send(404, {"error": "unknown job"})
            try:
                since = max(0, int(q.get("since", "0") or 0))
            except ValueError:
                since = 0
            with JOBS_LOCK:
                evs = job["events"][since:]
                done = job["done"]
            return self._send(200, dict(events=evs, next=since + len(evs), done=done))
        m = re.fullmatch(r"/data/audio/([A-Za-z0-9_.\-]+\.wav)", p)
        if m:
            f = os.path.join(B.DATA, "audio", m.group(1))
            if os.path.exists(f):
                raw = open(f, "rb").read()
                total = len(raw)
                rng = self.headers.get("Range")
                if rng:
                    rm = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
                    if rm:
                        s_str, e_str = rm.groups()
                        start = int(s_str) if s_str else max(0, total - int(e_str or 0))
                        end = int(e_str) if e_str else total - 1
                        end = min(end, total - 1)
                        if 0 <= start <= end < total:
                            return self._send(
                                206,
                                raw[start:end + 1],
                                "audio/wav",
                                {
                                    "Accept-Ranges": "bytes",
                                    "Content-Range": "bytes %d-%d/%d" % (start, end, total),
                                    "Cache-Control": "max-age=86400",
                                },
                            )
                        return self._send(416, b"", "audio/wav", {"Content-Range": "bytes */%d" % total})
                return self._send(200, raw, "audio/wav", {"Accept-Ranges": "bytes", "Cache-Control": "max-age=86400"})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        p = self.path.split("?")[0]
        try:
            body = self._json()
        except Exception:
            return self._send(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self._send(400, {"error": "json body must be an object"})
        text = re.sub(r"\s+", " ", str(body.get("text", ""))).strip()
        if p == "/api/parse":
            if not text or len(text) > MAX_CHARS:
                return self._send(400, {"error": "order text must be 1-%d characters" % MAX_CHARS})
            if not take_quota("parses", PARSE_DAILY_CAP):
                return self._send(429, {"error": "daily cap for locking fields reached, try again tomorrow"})
            try:
                return self._send(200, {"locked": B.extract(text)})
            except Exception:
                log_err("parse")
                return self._send(502, {"error": "couldn't parse that order right now, try again"})
        if p == "/api/run":
            voice = body.get("voice") if body.get("voice") in VOICES else VOICES[0]
            locked = body.get("locked")
            if not text or len(text) > MAX_CHARS or not valid_locked(locked):
                return self._send(400, {"error": "need order text (max %d chars) and a locked order: 1-6 items, short "
                                                 "text fields (max %d chars), at most %d extras each"
                                                 % (MAX_CHARS, MAX_FIELD_CHARS, MAX_LIST)})
            if not RUN_SLOT.acquire(blocking=False):
                return self._send(429, {"error": "another order is running, try again in a few seconds"})
            started = False
            try:
                if not take_quota("runs", DAILY_CAP):
                    return self._send(429, {"error": "daily run cap reached, try again tomorrow"})
                prune_jobs()
                jid = uuid.uuid4().hex[:12]
                with JOBS_LOCK:
                    JOBS[jid] = {"events": [], "done": False, "created": time.time()}
                threading.Thread(target=run_job, args=(jid, text, voice, locked), daemon=True).start()
                started = True
                return self._send(200, {"job": jid})
            finally:
                if not started:
                    RUN_SLOT.release()
        return self._send(404, {"error": "not found"})


if __name__ == "__main__":
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), H)
    print("bad line listening on :%d" % PORT, flush=True)
    srv.serve_forever()
