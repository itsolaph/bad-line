"""Bad Line core: connectors, noise chain, extraction, comparator, rewrite loop.

Stdlib only. Runs on a Fly Sprite; every paid call goes through Sprites connectors,
so no API key ever lives in this code or on disk.
"""
import array, concurrent.futures as cf, hashlib, json, math, os, random, re, shutil, subprocess, sys
import tempfile, threading, time, urllib.error, urllib.request, wave

ROOT = os.environ.get("BADLINE_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "fixtures")
DATA = os.environ.get("BADLINE_DATA") or os.path.join(ROOT, "data")
FF = os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
SR = 16000
TARGET_ACTIVE_DBFS = -20.0
CAFE_SNR = 1.0                      # pre-registered in results/PREREG.md (was 5 dB in fixtures v1)
BADLINE_SNR = 8.0                   # pre-registered in results/PREREG.md (was 0 dB in fixtures v1)
STRESS_SNR = {"cafe": 5.0, "bad_line": 0.0}   # the original v1 fixture levels, kept as a stress row
BED_SECONDS = 40.0
CAFE_REL = dict(babble_db=0.0, clatter_db=-9.0, pink_db=-15.0)
PINK_RMS_DB_AT_1 = -13.97          # measured once by scripts/build_fixtures.py (manifest.json)
BABBLE_BED = os.path.join(FIX, "noise", "babble_bed.wav")
CLATTER_BED = os.path.join(FIX, "noise", "clatter_bed.wav")
CONDITIONS = ("cafe", "bad_line")
MAX_SPEECH_S = 38.0                 # noise beds are 40 s long

TTS_MODEL = os.environ.get("BADLINE_TTS_MODEL", "elevenlabs/eleven-multilingual-v2")
STT_QUERY = "model=nova-3&smart_format=true"   # identical for every attempt, no keyterm hints
EXTRACT_MODEL = os.environ.get("BADLINE_EXTRACT_MODEL", "deepseek/deepseek-v4.1-flash-1214")
REWRITE_MODEL = os.environ.get("BADLINE_REWRITE_MODEL", "google/gemini-4-hydrogen")
MAX_REWRITES = int(os.environ.get("BADLINE_MAX_REWRITES", "3"))
PROBE_SEEDS = int(os.environ.get("BADLINE_PROBE_SEEDS", "2"))
FIRST_CANDIDATES = int(os.environ.get("BADLINE_FIRST_CANDIDATES", "2"))
MAX_SCRIPT_CHARS = int(os.environ.get("BADLINE_MAX_SCRIPT_CHARS", "600"))


def _load_connectors():
    p = os.environ.get("BADLINE_CONNECTORS") or os.path.join(ROOT, "connectors.json")
    with open(p) as f:
        c = json.load(f)
    return c["deepgram"].rstrip("/"), c["openrouter"].rstrip("/")


DG, OR = _load_connectors()
os.makedirs(DATA, exist_ok=True)
for sub in ("cache/tts", "audio", "tmp"):
    os.makedirs(os.path.join(DATA, sub), exist_ok=True)

# ------------------------------------------------------------------ usage meter
USAGE = dict(stt_calls=0, stt_audio_s=0.0, tts_calls=0, tts_chars=0, tts_cached=0,
             llm_calls=0, llm_prompt_tokens=0, llm_completion_tokens=0, llm_cost_usd=0.0)
_ulock = threading.Lock()


def _use(**kw):
    with _ulock:
        for k, v in kw.items():
            USAGE[k] = USAGE.get(k, 0) + (v or 0)


def usage_snapshot():
    with _ulock:
        return dict(USAGE)


# ------------------------------------------------------------------ http
def http_post(url, data, headers, timeout=90, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read(), r.headers
        except urllib.error.HTTPError as e:
            last = "HTTP %s %r" % (e.code, e.read()[:300])
            if e.code in (400, 401, 403, 404, 422):
                break
        except Exception as e:  # network blips, timeouts
            last = repr(e)[:300]
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(last)


# ------------------------------------------------------------------ connectors
def stt(wav_path):
    with open(wav_path, "rb") as f:
        data = f.read()
    raw, _ = http_post(DG + "/v1/listen?" + STT_QUERY, data, {"Content-Type": "audio/wav"}, timeout=60)
    j = json.loads(raw)
    alt = j["results"]["channels"][0]["alternatives"][0]
    _use(stt_calls=1, stt_audio_s=float(j.get("metadata", {}).get("duration") or 0))
    return alt.get("transcript", ""), alt.get("confidence")


def chat(model, messages, schema=None, temperature=0, max_tokens=2000, reasoning=None):
    cur_max, cur_reason = max_tokens, reasoning
    for attempt in range(2):
        body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": cur_max,
                "usage": {"include": True}}
        if cur_reason is not None:
            body["reasoning"] = cur_reason
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "out", "strict": True, "schema": schema}}
            body["provider"] = {"require_parameters": True}
        raw, _ = http_post(OR + "/v1/chat/completions", json.dumps(body).encode(),
                           {"Content-Type": "application/json"}, timeout=90)
        j = json.loads(raw)
        if "choices" not in j:
            raise RuntimeError("llm error: %r" % (j.get("error") or j)[:300])
        u = j.get("usage") or {}
        _use(llm_calls=1, llm_prompt_tokens=u.get("prompt_tokens"), llm_completion_tokens=u.get("completion_tokens"),
             llm_cost_usd=u.get("cost"))
        content = j["choices"][0]["message"].get("content") or ""
        finish = j["choices"][0].get("finish_reason")
        if content.strip():
            break
        if attempt == 0 and finish == "length":
            cur_max = max(cur_max * 2, 4000)
            cur_reason = {"enabled": False}
            continue
        raise RuntimeError("empty llm content (finish_reason=%s, completion_tokens=%s)" % (
            finish, u.get("completion_tokens")))
    if not schema:
        return content
    m = re.search(r"\{.*\}", content, re.S)
    return json.loads(m.group(0) if m else content)


def tts(text, voice):
    """Same provider, model and voice as the fixture originals. Cached by text, since output isn't reproducible."""
    h = hashlib.sha1(("%s|%s|%s" % (TTS_MODEL, voice, text)).encode()).hexdigest()[:16]
    out = os.path.join(DATA, "cache", "tts", "%s_%s.mp3" % (voice, h))
    if os.path.exists(out) and os.path.getsize(out) > 1000:
        _use(tts_cached=1)
        return out, True
    body = json.dumps({"model": TTS_MODEL, "input": text, "voice": voice, "response_format": "mp3"}).encode()
    raw, hdr = http_post(OR + "/v1/audio/speech", body, {"Content-Type": "application/json"}, timeout=120)
    ct = hdr.get("Content-Type", "")
    if not ct.startswith("audio") or len(raw) < 1000:
        raise RuntimeError("bad tts response %s %d %r" % (ct, len(raw), raw[:200]))
    tmp = out + ".part"
    with open(tmp, "wb") as f:
        f.write(raw)
    os.replace(tmp, out)
    _use(tts_calls=1, tts_chars=len(text))
    return out, False


# ------------------------------------------------------------------ audio (ported from scripts/build_fixtures.py)
def seed_of(*parts):
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def ff(*args):
    cmd = [FF, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + [str(a) for a in args]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s\n%s" % (" ".join(cmd)[:400], r.stderr[-800:]))


def max_volume_db(path):
    r = subprocess.run([FF, "-nostdin", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", r.stderr)
    return float(m.group(1)) if m and m.group(1) != "-inf" else -200.0


def read_wav(path):
    with wave.open(path, "rb") as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1, path
        sr = w.getframerate()
        a = array.array("h")
        a.frombytes(w.readframes(w.getnframes()))
    if sys.byteorder != "little":
        a.byteswap()
    return a, sr


def db(x):
    return 20 * math.log10(x) if x > 0 else -200.0


def stats(path):
    a, sr = read_wav(path)
    n = len(a)
    fl = int(0.02 * sr)
    frames = []
    tot = 0.0
    for i in range(0, n - fl + 1, fl):
        s = float(sum(v * v for v in a[i:i + fl]))
        tot += s
        frames.append(s / fl)
    peak = max(max(a), -min(a)) if n else 0
    clips = a.count(32767) + a.count(-32767) + a.count(-32768)
    rms_all = math.sqrt(tot / max(1, len(frames) * fl)) / 32768
    mx = max(frames) if frames else 0
    thr = max(mx * 10 ** (-35 / 10), (10 ** (-60 / 20) * 32768) ** 2)
    act = [f for f in frames if f >= thr]
    active_rms = math.sqrt(sum(act) / len(act)) / 32768 if act else 0.0
    return dict(duration_s=round(n / sr, 3), rms_dbfs=round(db(rms_all), 2), active_rms_dbfs=round(db(active_rms), 2),
                peak_dbfs=round(db(peak / 32768), 2), clipped_samples=clips, _rms=rms_all, _active=active_rms)


def decode_norm(src, out_wav, tmpdir, pre=0.25, post=0.4):
    """Any audio -> 16 kHz mono s16 with the fixtures' padding, active speech at -20 dBFS RMS."""
    tmp = os.path.join(tmpdir, "dec.wav")
    ff("-i", src, "-af", "aresample=%d,adelay=%d:all=1,apad=pad_dur=%s" % (SR, int(pre * 1000), post),
       "-ac", 1, "-ar", SR, "-c:a", "pcm_s16le", tmp)
    s = stats(tmp)
    g = min(TARGET_ACTIVE_DBFS - s["active_rms_dbfs"], -1.0 - s["peak_dbfs"])
    ff("-i", tmp, "-af", "volume=%.3fdB" % g, "-c:a", "pcm_s16le", out_wav)
    return out_wav


def _finalize(tmp_f32, out_wav, extra_af=None, peak_target=-1.0):
    g = min(0.0, peak_target - max_volume_db(tmp_f32))
    af = (extra_af + "," if extra_af else "") + "volume=%.3fdB" % g
    ff("-i", tmp_f32, "-af", af, "-ac", 1, "-ar", SR, "-c:a", "pcm_s16le", out_wav)
    return g


def degrade(clean_wav, cond, seed, out_wav, ref_duration=None, snr=None):
    """Apply one noise condition. Identical chain to the fixtures; the seed fixes offsets, pink seed and dropouts.
    bad_line keeps the fixtures' dropout density: 3 dropouts per ref_duration seconds of padded speech."""
    cs = stats(clean_wav)
    D, S_act = cs["duration_s"], cs["_active"]
    if D > MAX_SPEECH_S:
        raise ValueError("speech too long for the 40 s noise beds: %.1fs" % D)
    meta = dict(condition=cond, seed=seed, duration_s=D)
    with tempfile.TemporaryDirectory(dir=os.path.join(DATA, "tmp")) as td:
        r = random.Random(seed)
        if cond == "cafe":
            o_b = round(r.uniform(0, BED_SECONDS - D - 0.1), 3)
            o_c = round(r.uniform(0, BED_SECONDS - D - 0.1), 3)
            pink_seed = seed % 2147483647
            amp = 10 ** ((-20 + CAFE_REL["pink_db"] - PINK_RMS_DB_AT_1) / 20)
            noise = os.path.join(td, "n.wav")
            ff("-i", BABBLE_BED, "-i", CLATTER_BED, "-f", "lavfi", "-i",
               "anoisesrc=color=pink:seed=%d:amplitude=%.6f:sample_rate=%d:duration=%s" % (pink_seed, amp, SR, D),
               "-filter_complex",
               "[0]atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS[b];"
               "[1]atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS,volume=%sdB[c];"
               "[b][c][2]amix=inputs=3:normalize=0:duration=first[n]" % (o_b, D, o_c, D, CAFE_REL["clatter_db"]),
               "-map", "[n]", "-c:a", "pcm_s16le", noise)
            cafe_snr = CAFE_SNR if snr is None else snr
            g = db(S_act) - db(stats(noise)["_rms"]) - cafe_snr
            mix = os.path.join(td, "m.wav")
            ff("-i", clean_wav, "-i", noise, "-filter_complex",
               "[1]volume=%.3fdB[n];[0][n]amix=inputs=2:normalize=0:duration=first[o]" % g,
               "-map", "[o]", "-c:a", "pcm_f32le", mix)
            _finalize(mix, out_wav)
            meta.update(snr_db=cafe_snr, babble_offset_s=o_b, clatter_offset_s=o_c, pink_seed=pink_seed)
        elif cond == "bad_line":
            o_b2 = round(r.uniform(0, BED_SECONDS - D - 0.1), 3)
            seg = os.path.join(td, "seg.wav")
            ff("-i", BABBLE_BED, "-af", "atrim=start=%s:duration=%s,asetpts=PTS-STARTPTS" % (o_b2, D),
               "-c:a", "pcm_s16le", seg)
            bl_snr = BADLINE_SNR if snr is None else snr
            g2 = db(S_act) - db(stats(seg)["_rms"]) - bl_snr
            mix2 = os.path.join(td, "m.wav")
            ff("-i", clean_wav, "-i", seg, "-filter_complex",
               "[1]volume=%.3fdB[n];[0][n]amix=inputs=2:normalize=0:duration=first[o]" % g2,
               "-map", "[o]", "-c:a", "pcm_f32le", mix2)
            pre_g = min(0.0, -3.0 - max_volume_db(mix2))
            amr = os.path.join(td, "c.amr")
            ff("-i", mix2, "-af",
               "volume=%.3fdB,highpass=f=300:poles=2,highpass=f=300:poles=2,lowpass=f=3400:poles=2,"
               "lowpass=f=3400:poles=2,aresample=8000" % pre_g,
               "-ac", 1, "-ar", 8000, "-c:a", "libopencore_amrnb", "-b:a", "4.75k", amr)
            n_drops = 3 if not ref_duration else max(3, int(round(3 * D / ref_duration)))
            drops, tries = [], 0
            while len(drops) < n_drops and tries < 200 * n_drops:
                tries += 1
                dur = round(r.uniform(0.08, 0.22), 3)
                st = round(r.uniform(0.3, max(0.4, D - 0.6 - dur)), 3)
                if all(st + dur + 0.25 < a or st > b + 0.25 for a, b in drops):
                    drops.append((st, round(st + dur, 3)))
            drops.sort()
            gate = "*".join("(1-between(t,%s,%s))" % (a, b) for a, b in drops)
            dec = os.path.join(td, "d.wav")
            ff("-i", amr, "-af", "aeval=exprs='val(0)*%s'" % gate, "-ac", 1, "-c:a", "pcm_f32le", dec)
            _finalize(dec, out_wav, extra_af="aresample=%d" % SR)
            meta.update(snr_db=bl_snr, babble_offset_s=o_b2, dropouts_s=[list(x) for x in drops])
        else:
            raise ValueError(cond)
    return meta


def heldout_seed(order_id, cond):
    return seed_of(order_id, cond)                      # exactly the fixture seeds


def probe_seed(order_id, cond, k):
    return seed_of(order_id, cond, "probe", str(k))     # never the held-out seed


# ------------------------------------------------------------------ extraction
_ITEM = {"type": "object", "additionalProperties": False,
         "required": ["quantity", "item", "size", "milk", "modifiers", "negations"],
         "properties": {"quantity": {"type": ["integer", "null"]}, "item": {"type": "string"},
                        "size": {"type": ["string", "null"]}, "milk": {"type": ["string", "null"]},
                        "modifiers": {"type": "array", "items": {"type": "string"}},
                        "negations": {"type": "array", "items": {"type": "string"}}}}
ORDER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
                "properties": {"items": {"type": "array", "items": _ITEM}}}

EXTRACT_RULES = """You are the order-taking parser at a cafe. You get a transcript of a customer's order, produced by speech recognition, and return the order as JSON.

Report what the transcript says. Read it the way an attentive barista would (obvious recognition spellings like "to lattes" for "two lattes" are fine to read through), but never invent or "fix" a detail the words don't support, and never fill in typical defaults.

Fields per item:
- quantity: integer. "a"/"an" = 1, "a dozen" = 12. If the caller states a number and then confirms or spells it ("fifteen, one five"), that is one number, not two.
- item: the product name, singular, lowercase, with its type words (e.g. "butter croissant", "iced green tea", "chai latte"). No size, milk or quantity in it.
- size: small/medium/large/regular/double/etc. as said, or null.
- milk: the milk type word (oat, almond, soy, whole, skim, coconut), "regular" if they only say "milk", "none" if they ask for it black or with no milk, null if milk isn't mentioned.
- modifiers: positive requests, add-ins, prep and timing, as short phrases ("extra hot", "two pumps of mint", "pickup at nine", "to go").
- negations: everything the caller excludes or negates, as short phrases in "no X" / "not X" form ("no sugar", "not decaf", "no dairy").
Rules:
- One entry per distinct item. If one quantity is split across different options ("two teas, one with soy, one with oat"), make one entry per variant.
- A request that covers several items ("no sugar in any of them", "to go") goes on every item it covers.
- If the caller repeats, reads back or confirms the order, merge it: count each item once.
- Ignore greetings, filler and anything that isn't part of the order. If the transcript has no usable order, return {"items": []}."""

_FEWSHOT = None


def _fewshot():
    global _FEWSHOT
    if _FEWSHOT is None:
        orders = load_orders()
        msgs = []
        for o in orders:
            if o["split"] != "calib":
                continue
            msgs.append({"role": "user", "content": "Transcript: " + o["spoken_text"]})
            msgs.append({"role": "assistant", "content": json.dumps(o["locked"])})
        _FEWSHOT = msgs
    return _FEWSHOT


def extract(transcript):
    if not transcript.strip():
        return {"items": []}
    msgs = [{"role": "system", "content": EXTRACT_RULES}] + _fewshot() + \
           [{"role": "user", "content": "Transcript: " + transcript}]
    return chat(EXTRACT_MODEL, msgs, schema=ORDER_SCHEMA, temperature=0, max_tokens=2000,
                reasoning={"enabled": False})


# ------------------------------------------------------------------ deterministic normalizer + comparator
NUMW = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
        "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
        "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "dozen": 12}
PHRASES = [(r"\bdo not\b", "dont"), (r"\bdon'?t\b", "dont"), (r"\bcan ?not\b", "cant"), (r"\bcan'?t\b", "cant"),
           (r"\bwon'?t\b", "wont"), (r"\bwill not\b", "wont"),
           (r"\b(take ?away|take ?out|to go)\b", "togo"), (r"\b(for here|dine in|eat in|to stay)\b", "forhere"),
           (r"\bpick[ -]?up\b", "pickup"), (r"\bwhip(ped)? cream\b", "whip"), (r"\bcream cheese\b", "creamcheese"),
           (r"\bdough ?nuts?\b", "donut"), (r"\b(non ?fat|fat ?free|skimmed)\b", "skim"),
           (r"\bdecaffeinated\b", "decaf"), (r"\bsugar ?free\b", "no sugar"), (r"\bdairy ?free\b", "no dairy")]
NEG_MARK = {"no", "not", "without", "dont", "cant", "wont", "never", "none", "nothing", "hold", "skip", "minus", "zero"}
STOP = {"a", "an", "the", "of", "on", "in", "at", "for", "with", "and", "please", "them", "it", "its", "any", "up",
        "some", "just", "i", "want", "would", "like", "have", "me", "my", "top", "either", "both", "all", "each",
        "too", "very", "also", "but", "so", "that", "is", "be", "thanks", "thank", "you", "cup", "cups", "to",
        "there", "this", "those", "these", "of", "thing", "need", "get", "please", "add", "added", "put", "make",
        "or", "as", "one's", "ones", "really", "much", "lot"}
SYN = {"sweetened": "sweet", "sweetener": "sweet", "sweeteners": "sweet", "sweeten": "sweet", "sweetner": "sweet",
       "heated": "warm", "heat": "warm", "warmed": "warm", "warming": "warm", "sliced": "slice", "toasted": "toast",
       "doughnut": "donut", "buttered": "butter", "espressos": "espresso", "pumps": "pump", "shots": "shot", "sandwiches": "sandwich",
       "sugars": "sugar", "ices": "ice", "teas": "tea", "dairies": "dairy"}
UN_EXC = {"under", "until", "unit", "union", "universal", "unique"}


def _norm_str(s):
    s = (s or "").lower().replace("\u2019", "'").replace("-", " ")
    for pat, rep in PHRASES:
        s = re.sub(pat, rep, s)
    s = re.sub(r"[^a-z0-9' ]+", " ", s).replace("'", "")
    return s.split()


def _stem(t):
    if t in NUMW:
        return str(NUMW[t])
    if t in SYN:
        return SYN[t]
    if len(t) > 4 and t.endswith("ches"):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith("ss"):
        return t[:-1]
    return t


def toks(s):
    return frozenset(x for x in (_stem(t) for t in _norm_str(s)) if x and x not in STOP)


def concept(phrase, neg=False):
    content = []
    for t in _norm_str(phrase):
        if t in NEG_MARK:
            neg = True
            continue
        if t.startswith("un") and len(t) > 5 and t not in UN_EXC:
            neg, t = True, t[2:]
        t = _stem(t)
        if t and t not in STOP:
            content.append(t)
    return frozenset(content), neg


MILK_WORDS = ("oat", "almond", "soy", "coconut", "whole", "skim", "cashew", "macadamia", "rice", "lactose")


def norm_milk(m):
    if m is None:
        return "none"
    tl = _norm_str(m)
    t = " ".join(tl)
    if t.startswith("unheard"):
        return "unheard"
    for k in MILK_WORDS:
        if k in tl or k + "s" in tl or k + "milk" in tl:
            return k
    if "half" in tl:
        return "half and half"
    if t in ("", "none", "no", "no milk", "black", "null"):
        return "none"
    if t in ("milk", "regular", "regular milk", "dairy", "normal", "normal milk", "cow", "cows milk", "2", "2%"):
        return "regular"
    return t


def ground(extracted, transcript):
    """Deterministic check that a named milk type is actually in the words, so 'oatmeal latte' is never quietly
    read as oat milk. Applied the same way to every transcript (original, rewrite, probes, held-out)."""
    words = set(_norm_str(transcript))
    out = json.loads(json.dumps(extracted or {"items": []}))
    for it in out.get("items") or []:
        nm = norm_milk(it.get("milk"))
        if nm in MILK_WORDS and not ({nm, nm + "s", nm + "milk"} & words):
            it["milk"] = "unheard (%s)" % it.get("milk")
    return out


def norm_size(s):
    if s is None:
        return None
    t = " ".join(_norm_str(s))
    return t or None


CLOSING = {"nothing else", "thats all", "that is all", "thats it", "that is it", "thats everything",
           "that is everything", "nothing more", "thats the order", "that is the order"}


def _concepts(item):
    out = []
    for m in item.get("modifiers") or []:
        if " ".join(_norm_str(m)) in CLOSING:
            continue
        c, n = concept(m, False)
        if c and not any(c == o[0] and n == o[1] for o in out):
            out.append([c, n, m])
    for m in item.get("negations") or []:
        if " ".join(_norm_str(m)) in CLOSING:
            continue
        c, n = concept(m, True)
        if c and not any(c == o[0] and n == o[1] for o in out):
            out.append([c, n, m])
    return out


def _jac(a, b):
    return len(a & b) / len(a | b) if (a or b) else 1.0


def _digits(s):
    return {x for x in s if x.isdigit()}


def _concept_score(a, b):
    a2, b2 = {x for x in a if not x.isdigit()}, {x for x in b if not x.isdigit()}
    if not a2 and not b2:
        return 3 if a == b else 0
    if a2 == b2:
        return 3
    if a2 and b2 and (a2 <= b2 or b2 <= a2):
        return 2
    if _jac(a2, b2) >= 0.5:
        return 1
    return 0


def compare_item(L, E, idx):
    """Diff one locked item against one extracted item. Returns list of diff dicts."""
    diffs = []
    Li, Ei = toks(L.get("item")), toks(E.get("item"))
    Ls, Es = norm_size(L.get("size")), norm_size(E.get("size"))
    Lc, Ec = _concepts(L), _concepts(E)
    # an extractor may fold a size or modifier word into the item name (or the reverse): accept that
    item_ok = Li == Ei
    absorbed_L, absorbed_E = set(), set()
    if not item_ok:
        extraE, extraL = Ei - Li, Li - Ei
        poolL = ({Ls} if Ls else set()) | {t for c in Lc if not c[1] for t in c[0]}
        poolE = ({Es} if Es else set()) | {t for c in Ec if not c[1] for t in c[0]}
        if Li and Ei and extraE <= poolL and extraL <= poolE:
            item_ok, absorbed_E, absorbed_L = True, extraE, extraL
    if not item_ok:
        diffs.append(dict(item=idx, field="item", kind="mismatch", expected=L.get("item"), got=E.get("item")))
    if L.get("quantity") != E.get("quantity"):
        diffs.append(dict(item=idx, field="quantity", kind="mismatch", expected=L.get("quantity"), got=E.get("quantity")))
    if Ls != Es and not (Ls and Ls in absorbed_E) and not (Es and Es in absorbed_L):
        diffs.append(dict(item=idx, field="size", kind="mismatch", expected=L.get("size"), got=E.get("size")))
    if norm_milk(L.get("milk")) != norm_milk(E.get("milk")):
        diffs.append(dict(item=idx, field="milk", kind="mismatch", expected=L.get("milk"), got=E.get("milk")))
    # words moved into the item name count as positive concepts on that side
    Ec = Ec + [[frozenset([t]), False, t] for t in absorbed_E]
    Lc = Lc + [[frozenset([t]), False, t] for t in absorbed_L]
    # concepts (modifiers + negations) with polarity
    pairs = sorted(((_concept_score(a[0], b[0]), i, j) for i, a in enumerate(Lc) for j, b in enumerate(Ec)),
                   reverse=True)
    usedL, usedE, match = set(), set(), {}
    for sc, i, j in pairs:
        if sc <= 0 or i in usedL or j in usedE:
            continue
        usedL.add(i); usedE.add(j); match[i] = j
    # size words the extractor tucked into modifiers ("double") are not insertions
    for i, (c, n, label) in enumerate(Lc):
        kind_base = "negation" if n else "modifier"
        if i not in match:
            diffs.append(dict(item=idx, field=kind_base + "s", kind=("negation_omitted" if n else "modifier_missing"),
                              expected=label, got=None))
            continue
        c2, n2, label2 = Ec[match[i]]
        if n != n2:
            diffs.append(dict(item=idx, field="negations", kind="negation_flip", expected=label, got=label2))
        elif _digits(c) != _digits(c2):
            diffs.append(dict(item=idx, field=kind_base + "s", kind="value_changed", expected=label, got=label2))
    for j, (c, n, label) in enumerate(Ec):
        if j in usedE:
            continue
        if not n and (c <= ({Ls} if Ls else set()) or c <= Li):
            continue
        # a second mention of something already matched: same polarity is just repetition, opposite is a flip
        dup = [i for i in match if _concept_score(Lc[i][0], c) > 0 and _digits(Lc[i][0]) == _digits(c)]
        if dup:
            if any(Lc[i][1] != n for i in dup) and not any(Lc[i][1] == n for i in dup):
                diffs.append(dict(item=idx, field="negations", kind="negation_flip", expected=Lc[dup[0]][2], got=label))
            continue
        diffs.append(dict(item=idx, field=("negations" if n else "modifiers"),
                          kind=("negation_inserted" if n else "modifier_inserted"), expected=None, got=label))
    return diffs


def compare(locked, extracted):
    """locked/extracted: {"items": [...]} -> dict(exact, diffs, neg_flips, neg_omitted, ...)."""
    Ls, Es = locked.get("items") or [], (extracted or {}).get("items") or []

    def score(L, E):
        s = 4 * _jac(toks(L.get("item")), toks(E.get("item")))
        s += 1.0 * (norm_milk(L.get("milk")) == norm_milk(E.get("milk")))
        s += 0.5 * (L.get("quantity") == E.get("quantity")) + 0.5 * (norm_size(L.get("size")) == norm_size(E.get("size")))
        return s
    pairs = sorted(((score(L, E), i, j) for i, L in enumerate(Ls) for j, E in enumerate(Es)), reverse=True)
    usedL, usedE, match = set(), set(), {}
    for sc, i, j in pairs:
        if i in usedL or j in usedE:
            continue
        if sc < 1.0 and not (len(Ls) == 1 and len(Es) == 1):
            continue
        usedL.add(i); usedE.add(j); match[i] = j
    diffs = []
    for i, L in enumerate(Ls):
        if i in match:
            diffs += compare_item(L, Es[match[i]], i)
        else:
            diffs.append(dict(item=i, field="item", kind="item_missing", expected=L.get("item"), got=None))
            for neg in L.get("negations") or []:
                diffs.append(dict(item=i, field="negations", kind="negation_omitted", expected=neg, got=None))
    for j, E in enumerate(Es):
        if j not in usedE:
            diffs.append(dict(item=None, field="item", kind="item_inserted", expected=None, got=E.get("item")))
    kinds = [d["kind"] for d in diffs]
    return dict(exact=not diffs, diffs=diffs, n_diffs=len(diffs),
                neg_flips=kinds.count("negation_flip"), neg_omitted=kinds.count("negation_omitted"),
                neg_inserted=kinds.count("negation_inserted"),
                fields_failed=sorted({d["field"] for d in diffs}))


def diff_text(diffs):
    out = []
    for d in diffs:
        k = d["kind"]
        if k == "mismatch":
            out.append("%s: expected %r, heard %r" % (d["field"], d["expected"], d["got"]))
        elif k == "negation_flip":
            out.append("negation flipped: %r came through as %r" % (d["expected"], d["got"]))
        elif k == "negation_omitted":
            out.append("negation lost: %r" % d["expected"])
        elif k == "modifier_missing":
            out.append("modifier lost: %r" % d["expected"])
        elif k == "value_changed":
            out.append("value changed: %r became %r" % (d["expected"], d["got"]))
        elif k == "item_missing":
            out.append("item lost: %r" % d["expected"])
        elif k in ("item_inserted", "modifier_inserted", "negation_inserted"):
            out.append("something added that wasn't ordered: %r" % d["got"])
        else:
            out.append(json.dumps(d))
    return out


# ------------------------------------------------------------------ orders
def load_orders():
    with open(os.path.join(FIX, "orders.json")) as f:
        orders = json.load(f)["orders"]
    extra = os.path.join(FIX, "orders_test2.json")
    if os.path.exists(extra):
        with open(extra) as f:
            orders += json.load(f)["orders"]
    return orders


# ------------------------------------------------------------------ logging
_llock = threading.Lock()


def log_event(path, **ev):
    ev.setdefault("ts", round(time.time(), 3))
    with _llock:
        with open(path, "a") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------ rewrite agent
REWRITE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["script", "changes"],
                  "properties": {"script": {"type": "string"},
                                 "changes": {"type": "array", "items": {"type": "string"}}}}

REWRITE_RULES = """You write what a voice agent says to a cafe's automated phone order line for a customer. The line is bad: background chatter, a narrow-band phone codec and short dropouts. A speech recognizer and a parser on the other end turn your words into an order. Rewrite the customer's message into a script that still parses to exactly the same order after that line.

Hard rules (break one and the script is thrown away):
1. Same order, exactly: every item, quantity, size, milk, modifier and negation in the locked order, and nothing else. No new items, sizes, milks, extras, preferences, times or names. Don't drop anything.
2. Numbers as words, never digits or symbols.
3. No contractions: "do not", "cannot".

What helps a recognizer on a bad line:
- Short sentences, one fact each.
- Quantities: say the number, then confirm it another way ("Fifteen. That is one five." / "Fifty. Five zero." / "Two. The number two."). Teen vs -ty numbers, two/to and four/for are the usual casualties.
- Each negation gets its own sentence, said twice in different words ("No sugar. Zero sugar." / "Not decaf. I repeat, not decaf."). Lead the sentence with "No" or "Not", right next to the thing it negates.
- Keep "to" and "for" away from quantities. "Takeaway" can replace "to go", "pickup order" can replace "for pickup", as long as the meaning is identical.
- End with a short read-back starting "To confirm:" that covers every item with its quantity, and every negation, once more.
- Stay under about seventy words.
- If you get notes about earlier tries, fix exactly what got lost or flipped and keep what worked."""


def rewrite(original, locked, feedback, temperature=0.3):
    user = "Customer's message:\n%s\n\nLocked order (must come through exactly, nothing added):\n%s" % (
        original, json.dumps(locked))
    if feedback:
        user += "\n\nNotes from earlier tries:\n- " + "\n- ".join(feedback)
    return chat(REWRITE_MODEL, [{"role": "system", "content": REWRITE_RULES}, {"role": "user", "content": user}],
                schema=REWRITE_SCHEMA, temperature=temperature, max_tokens=3000, reasoning={"effort": "low"})


def listen(wav, locked):
    """STT + extract + compare for one audio file."""
    t = time.time()
    tr, conf = stt(wav)
    t_stt = time.time() - t
    ex = ground(extract(tr), tr)
    c = compare(locked, ex)
    return dict(transcript=tr, confidence=conf, extracted=ex, exact=c["exact"], diffs=c["diffs"],
                neg_flips=c["neg_flips"], neg_omitted=c["neg_omitted"], n_diffs=c["n_diffs"],
                stt_s=round(t_stt, 2), total_s=round(time.time() - t, 2))


def probe(clean_wav, order_key, locked, ref_duration, tag, pool, seed_fn=None, conds=CONDITIONS):
    """Degrade under the agent's probe seeds (never the held-out seeds), then listen. Runs in parallel."""
    seed_fn = seed_fn or (lambda c, k: probe_seed(order_key, c, k))
    jobs = []
    for c in conds:
        for k in range(PROBE_SEEDS):
            jobs.append((c, k))

    def one(job):
        c, k = job
        out = os.path.join(DATA, "audio", "%s_%s_p%d.wav" % (tag, c, k))
        meta = degrade(clean_wav, c, seed_fn(c, k), out, ref_duration=ref_duration)
        r = listen(out, locked)
        r.update(condition=c, probe=k, seed=meta["seed"], audio=os.path.relpath(out, DATA))
        return r
    return list(pool.map(one, jobs))


def _probe_notes(label, script, res):
    notes = []
    for r in res:
        if r["exact"]:
            continue
        notes.append("%s, %s noise: the line heard \"%s\" -> %s" % (
            label, r["condition"].replace("_", " "), r["transcript"], "; ".join(diff_text(r["diffs"]))))
    ok = sum(r["exact"] for r in res)
    head = "%s%s came through exactly in %d of %d noisy test calls." % (
        label, (" (\"%s\")" % script) if script else "", ok, len(res))
    return [head] + notes


def run_agent(order, clean_wav, run_id, log_path, pool, on_event=None):
    """Rewrite loop for one order. Acceptance uses probe noise only; the caller evaluates held-out noise separately."""
    t0 = time.time()
    oid, locked, voice = order["id"], order["locked"], order["voice"]
    key = "%s_%s" % (run_id, oid)
    ref_D = stats(clean_wav)["duration_s"]

    def emit(stage, **kw):
        ev = dict(run_id=run_id, order_id=oid, stage=stage, t=round(time.time() - t0, 2), **kw)
        log_event(log_path, **ev)
        if on_event:
            on_event(ev)
        return ev

    emit("start", text=order["spoken_text"], locked=locked, voice=voice, ref_duration_s=ref_D)
    fut_orig = pool.submit(probe, clean_wav, oid, locked, ref_D, key + "_orig", pool)
    feedback, attempts, first_result_s, orig_res = [], [], None, None
    for k in range(1, MAX_REWRITES + 1):
        # try 1 drafts N candidates in parallel and sends the first that passes the text guard,
        # so one rejected draft doesn't cost a whole extra round trip before the first verified result
        n_cand = FIRST_CANDIDATES if k == 1 else 1
        fb = feedback if k > 1 else []
        rws = list(pool.map(lambda i: rewrite(order["spoken_text"], locked, fb, temperature=0.3 + 0.4 * i),
                            range(n_cand)))
        scripts = [re.sub(r"\s+", " ", r["script"]).strip() for r in rws]
        # anything this long would run 30 s+ of speech; refuse it before paying for TTS
        long_i = [i for i, s in enumerate(scripts) if len(s) > MAX_SCRIPT_CHARS]
        for i in long_i:
            emit("rewrite_rejected", attempt=k, candidate=i, script=scripts[i][:MAX_SCRIPT_CHARS] + "...",
                 guard=["too long: %d characters (limit %d)" % (len(scripts[i]), MAX_SCRIPT_CHARS)])
            attempts.append(dict(attempt=k, candidate=i, script=scripts[i], guard_ok=False, guard=["too long"]))
            feedback.append("Draft %d%s was %d characters; stay well under %d." % (
                k, chr(97 + i) if n_cand > 1 else "", len(scripts[i]), MAX_SCRIPT_CHARS))
        keep = [i for i in range(len(scripts)) if i not in long_i]
        if not keep:
            continue
        rws, scripts = [rws[i] for i in keep], [scripts[i] for i in keep]
        g_futs = [pool.submit(lambda s=s: compare(locked, ground(extract(s), s))) for s in scripts]
        t_fut = pool.submit(tts, scripts[0], voice)
        chosen_i, rejected = None, []
        for i, gf in enumerate(g_futs):
            g = gf.result()
            if g["exact"]:
                chosen_i = i
                break
            rejected.append((i, g))
        for i, g in rejected:
            ci = keep[i]
            label = "%d%s" % (k, chr(97 + ci) if n_cand > 1 else "")
            emit("rewrite_rejected", attempt=k, candidate=ci, script=scripts[i], guard=diff_text(g["diffs"]),
                 changes=rws[i]["changes"])
            attempts.append(dict(attempt=k, candidate=ci, script=scripts[i], guard_ok=False, guard=diff_text(g["diffs"])))
            feedback.append("Draft %s was thrown away before sending. Read as plain text, the script %s. It has to "
                            "say the locked order exactly." % (label, "; ".join(diff_text(g["diffs"]))))
        if chosen_i is None:
            try:
                t_fut.result()
            except Exception:
                pass
            continue
        rw, script = rws[chosen_i], scripts[chosen_i]
        if chosen_i == 0:
            mp3, cached = t_fut.result()
        else:
            mp3, cached = tts(script, voice)
        wav = os.path.join(DATA, "audio", "%s_a%d.wav" % (key, k))
        with tempfile.TemporaryDirectory(dir=os.path.join(DATA, "tmp")) as td:
            decode_norm(mp3, wav, td)
        D = stats(wav)["duration_s"]
        if D > MAX_SPEECH_S:
            emit("rewrite_rejected", attempt=k, script=script, guard=["too long: %.1fs" % D])
            attempts.append(dict(attempt=k, script=script, guard_ok=False, guard=["too long"]))
            feedback.append("Try %d ran %.0f seconds; keep it much shorter." % (k, D))
            continue
        res = probe(wav, oid, locked, ref_D, "%s_a%d" % (key, k), pool)
        n_ok = sum(r["exact"] for r in res)
        flips = sum(r["neg_flips"] for r in res)
        ndiff = sum(r["n_diffs"] for r in res)
        if first_result_s is None:
            first_result_s = round(time.time() - t0, 2)
        att = dict(attempt=k, script=script, guard_ok=True, audio=os.path.relpath(wav, DATA), duration_s=D,
                   tts_cached=cached, probes_exact=n_ok, probes_total=len(res), probe_flips=flips, probe_diffs=ndiff,
                   changes=rw["changes"])
        attempts.append(att)
        emit("attempt", probes=res, **att)
        if orig_res is None:
            orig_res = fut_orig.result()
            emit("original_probe", probes=orig_res, probes_exact=sum(r["exact"] for r in orig_res))
            feedback += _probe_notes("The customer's original wording", None, orig_res)
        if n_ok == len(res):
            break
        feedback += _probe_notes("Try %d" % k, script, res)
    if orig_res is None:
        orig_res = fut_orig.result()
        emit("original_probe", probes=orig_res, probes_exact=sum(r["exact"] for r in orig_res))
    ok = [a for a in attempts if a["guard_ok"]]
    best = max(ok, key=lambda a: (a["probes_exact"], -a["probe_flips"], -a["probe_diffs"], -a["attempt"])) if ok else None
    accepted = bool(best and best["probes_exact"] == best["probes_total"])
    emit("done", chosen=best and best["attempt"], accepted=accepted, first_result_s=first_result_s,
         total_s=round(time.time() - t0, 2), n_attempts=len(attempts))
    return dict(order_id=oid, attempts=attempts, chosen=best, accepted=accepted, first_result_s=first_result_s,
                total_s=round(time.time() - t0, 2), original_probe=orig_res, ref_duration_s=ref_D)
