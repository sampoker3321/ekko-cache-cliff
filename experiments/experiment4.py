import json, time, hashlib, urllib.request, urllib.error, os, random

CFG = os.environ.get("HERMES_CONFIG", os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml"))
OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp4.jsonl"))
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

rnd = random.Random(31415926)
words = ["alpha", "beta", "gamma", "delta", "cache", "prefix", "channel", "bucket", "shard",
         "account", "profile", "buffer", "window", "segment", "ledger", "vector", "trace"]
def block(n):
    return " ".join(rnd.choice(words) for _ in range(n))

system = ("You are a cache capacity test harness. Read silently.\n" + block(4000))
u1 = ("Prefix ONE. Reply ACK.\n" + block(110000) + "\nEND ONE. Reply exactly ACK.")
u2 = ("Prefix TWO. Reply ACK.\n" + block(110000) + "\nEND TWO. Reply exactly ACK.")
P1 = [{"role": "system", "content": system}, {"role": "user", "content": u1}]
P2 = [{"role": "system", "content": system}, {"role": "user", "content": u2}]
sha1 = hashlib.sha256(json.dumps(P1).encode()).hexdigest()[:12]
sha2 = hashlib.sha256(json.dumps(P2).encode()).hexdigest()[:12]
HDRS = ["Server", "Via", "X-Amz-Cf-Pop", "L-VIA", "L-VERSION", "L-Request-Id", "X-Ds-Trace-Id", "X-Oneapi-Request-Id"]

def one(idx, tag, msgs):
    body = {"model": "[Cloud]DeepSeek-V4.1-Flash", "messages": msgs,
            "max_tokens": 4, "stream": False, "temperature": 0}
    req = urllib.request.Request(BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    rec = {"i": idx, "prefix": tag, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "prompt_sha": sha1 if tag == "P1" else sha2}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.loads(r.read())
            rec["status"] = r.status
            rec["headers"] = {h: r.headers.get(h) for h in HDRS}
            u = d.get("usage") or {}
            rec["prompt_tokens"] = u.get("prompt_tokens")
            rec["hit"] = u.get("prompt_cache_hit_tokens")
            rec["miss"] = u.get("prompt_cache_miss_tokens")
            rec["fingerprint"] = d.get("system_fingerprint")
    except urllib.error.HTTPError as e:
        rec["status"] = e.code; rec["error"] = e.read()[:300].decode("utf-8", "replace")
    except Exception as e:
        rec["status"] = -1; rec["error"] = repr(e)[:300]
    rec["elapsed_ms"] = round((time.time() - t0) * 1000)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    pt = rec.get("prompt_tokens") or 0; hit = rec.get("hit") or 0
    rate = hit / pt * 100 if pt else 0
    print(f"{'MISS' if rate < 50 else 'hit '} #{idx:02d} {tag} st={rec['status']} prompt={pt} "
          f"hit={hit} rate={rate:5.1f}% node={rec.get('headers',{}).get('L-VIA')}", flush=True)
    return rate

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    print("P1", sha1, "P2", sha2, "chars", len(json.dumps(P1)), len(json.dumps(P2)), flush=True)
    one(1, "P1", P1); time.sleep(2)
    one(2, "P2", P2); time.sleep(2)
    i = 3
    for rnd_ in range(8):
        one(i, "P1", P1); time.sleep(2); i += 1
        one(i, "P2", P2); time.sleep(2); i += 1

main()
