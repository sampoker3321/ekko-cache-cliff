import json, time, hashlib, urllib.request, urllib.error, os, random, string

CFG = os.environ.get("HERMES_CONFIG", os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml"))
OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp1.jsonl"))
os.makedirs(os.path.dirname(OUT), exist_ok=True)

def load_provider(name, cfg_path=CFG):
    base = key = None
    cur = None
    for line in open(cfg_path, encoding="utf-8"):
        s = line.strip()
        if s.startswith("- name:"):
            cur = s.split(":", 1)[1].strip()
        elif cur == name and s.startswith("base_url:"):
            base = s.split(":", 1)[1].strip()
        elif cur == name and s.startswith("api_key:"):
            key = s.split(":", 1)[1].strip()
    return base, key

BASE, KEY = load_provider(os.environ.get("EXP_PROVIDER", "cdn.sta1n.cn"))
assert BASE and KEY

# stable pseudo-random but fixed block, generated once per run
rnd = random.Random(20261112)
words = ["token", "cache", "prefix", "router", "account", "session", "stream", "context",
         "segment", "backend", "relay", "payload", "header", "trace", "bucket", "window"]
def block(n):
    return " ".join(rnd.choice(words) for _ in range(n))

system = ("You are a cache-stability test harness. Repeat nothing. Follow the instruction exactly.\n"
          + block(7500))
user = ("The following is a synthetic log block. Read it silently and reply with exactly ACK.\n"
        + block(10000) + "\nEND LOG. Reply with exactly: ACK")
prompt_sha = hashlib.sha256((system + "\x00" + user).encode()).hexdigest()[:16]

BODY = {
    "model": "[Cloud]DeepSeek-V4.1-Flash",
    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    "max_tokens": 4,
    "stream": False,
    "temperature": 0,
}
HDRS = ["Server", "Via", "X-Amz-Cf-Pop", "X-Cache", "L-VIA", "L-VERSION", "L-Request-Id",
        "X-Ds-Trace-Id", "X-Oneapi-Request-Id"]

def one(idx, phase):
    req = urllib.request.Request(
        BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(BODY).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
        method="POST")
    t0 = time.time()
    rec = {"i": idx, "phase": phase, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "prompt_sha": prompt_sha}
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read()
            rec["status"] = r.status
            rec["headers"] = {h: r.headers.get(h) for h in HDRS}
            d = json.loads(raw)
            u = d.get("usage") or {}
            rec["prompt_tokens"] = u.get("prompt_tokens")
            rec["hit"] = u.get("prompt_cache_hit_tokens")
            rec["miss"] = u.get("prompt_cache_miss_tokens")
            rec["cached_tokens"] = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
    except urllib.error.HTTPError as e:
        rec["status"] = e.code
        rec["error"] = e.read()[:300].decode("utf-8", "replace")
    except Exception as e:
        rec["status"] = -1
        rec["error"] = repr(e)[:300]
    rec["elapsed_ms"] = round((time.time() - t0) * 1000)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    pt = rec.get("prompt_tokens") or 0
    hit = rec.get("hit") or 0
    print(f"{phase} #{idx:02d} st={rec['status']} prompt={pt} hit={hit} miss={rec.get('miss')} "
          f"rate={hit/pt*100 if pt else 0:5.1f}% node={rec.get('headers',{}).get('L-VIA')} "
          f"ds={str(rec.get('headers',{}).get('X-Ds-Trace-Id'))[:10]} cf={rec.get('headers',{}).get('X-Amz-Cf-Pop')}", flush=True)
    return rec

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    print("prompt_sha", prompt_sha, "system+user chars", len(system), len(user), flush=True)
    i = 0
    for i in range(1, 16):          # A: 15 sequential, 2s gap
        one(i, "A"); time.sleep(2)
    time.sleep(120)                  # idle 2 min
    for i in range(16, 21):          # B: 5 after idle
        one(i, "B"); time.sleep(2)
    for i in range(21, 33):          # C: 12 rapid, 0.4s gap
        one(i, "C"); time.sleep(0.4)

main()
