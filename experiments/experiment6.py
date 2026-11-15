import json, time, hashlib, urllib.request, urllib.error, os, random

OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp6.jsonl"))
os.makedirs(os.path.dirname(OUT), exist_ok=True)

CFG = os.environ.get("HERMES_CONFIG", os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml"))

def load_cfg_provider(name, cfg_path=CFG):
    base = key = cur = None
    for line in open(cfg_path, encoding="utf-8"):
        s = line.strip()
        if s.startswith("- name:"):
            cur = s.split(":", 1)[1].strip()
        elif cur == name and s.startswith("base_url:"):
            base = s.split(":", 1)[1].strip()
        elif cur == name and s.startswith("api_key:"):
            key = s.split(":", 1)[1].strip()
    return base, key

STA_BASE, STA_KEY = load_cfg_provider(os.environ.get("EXP_PROVIDER", "cdn.sta1n.cn"))
assert STA_BASE and STA_KEY

rnd = random.Random(11223344)
words = ["alpha", "beta", "gamma", "delta", "cache", "prefix", "channel", "bucket", "shard",
         "account", "profile", "buffer", "window", "segment", "ledger", "vector", "trace",
         "token", "router", "session", "stream", "context", "relay", "payload", "header"]
def block(n):
    return " ".join(rnd.choice(words) for _ in range(n))
system = ("You are a very-long-context cache harness. Read silently.\n" + block(3500))
user = ("Synthetic long log. Reply with exactly ACK.\n" + block(200000) + "\nEND. Reply exactly ACK.")
tools = [{"type": "function", "function": {"name": f"tool_{i}",
          "description": "Synthetic diagnostic tool. " + block(30),
          "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}
         for i in range(20)]
BODY = {"model": "[Cloud]DeepSeek-V4.1-Flash",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "tools": tools, "max_tokens": 4, "stream": True, "temperature": 0,
        "stream_options": {"include_usage": True}}
prompt_sha = hashlib.sha256((system + "\x00" + user + "\x00" + json.dumps(tools)).encode()).hexdigest()[:12]
HDRS = ["L-VIA", "L-VERSION", "L-Request-Id", "X-Ds-Trace-Id", "X-Oneapi-Request-Id", "X-Amz-Cf-Pop"]

def one(idx, phase):
    req = urllib.request.Request(STA_BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(BODY).encode(),
        headers={"Authorization": "Bearer " + STA_KEY, "Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    rec = {"i": idx, "phase": phase, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "prompt_sha": prompt_sha}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
            rec["status"] = r.status
            rec["headers"] = {h: r.headers.get(h) for h in HDRS}
            usage = None
            for line in raw.decode("utf-8", "replace").splitlines():
                if not line.startswith("data:"):
                    continue
                s = line[5:].strip()
                if not s or s == "[DONE]":
                    continue
                try:
                    j = json.loads(s)
                except Exception:
                    continue
                if isinstance(j.get("usage"), dict):
                    usage = j["usage"]
            u = usage or {}
            rec["prompt_tokens"] = u.get("prompt_tokens")
            rec["hit"] = u.get("prompt_cache_hit_tokens")
            rec["miss"] = u.get("prompt_cache_miss_tokens")
    except urllib.error.HTTPError as e:
        rec["status"] = e.code; rec["error"] = e.read()[:300].decode("utf-8", "replace")
    except Exception as e:
        rec["status"] = -1; rec["error"] = repr(e)[:300]
    rec["elapsed_ms"] = round((time.time() - t0) * 1000)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    pt = rec.get("prompt_tokens") or 0; hit = rec.get("hit") or 0
    rate = hit / pt * 100 if pt else 0
    print(f"{'MISS' if rate < 50 else 'hit '} #{idx:02d} {phase} st={rec['status']} prompt={pt} "
          f"hit={hit} rate={rate:5.1f}% node={rec.get('headers',{}).get('L-VIA')}", flush=True)
    return rate

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    print("prompt_sha", prompt_sha, "chars", len(system), len(user), flush=True)
    for i in range(1, 4):
        one(i, "W"); time.sleep(2)
    time.sleep(180)
    for i in range(4, 6):
        one(i, "B180"); time.sleep(2)
    time.sleep(300)
    for i in range(6, 8):
        one(i, "C300"); time.sleep(2)

main()
