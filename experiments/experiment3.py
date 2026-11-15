import json, time, hashlib, urllib.request, urllib.error, os, random

CFG = os.environ.get("HERMES_CONFIG", os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml"))
OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp3.jsonl"))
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

rnd = random.Random(778899)
words = ["token", "cache", "prefix", "router", "account", "session", "stream", "context",
         "segment", "backend", "relay", "payload", "header", "trace", "bucket", "window",
         "anchor", "ledger", "vector", "shard", "quorum", "latency"]
def block(n):
    return " ".join(rnd.choice(words) for _ in range(n))
system = ("You are a long-context cache stability test harness. Read silently.\n" + block(5000))
user = ("Synthetic long log follows. Reply with exactly ACK.\n" + block(50000) + "\nEND. Reply with exactly: ACK")
tools = [{"type": "function", "function": {"name": f"tool_{i}",
          "description": "Synthetic diagnostic tool. " + block(40),
          "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                        "query": {"type": "string"}}, "required": ["path"]}}} for i in range(20)]
prompt_sha = hashlib.sha256((system + "\x00" + user + "\x00" + json.dumps(tools)).encode()).hexdigest()[:16]
BODY = {"model": "[Cloud]DeepSeek-V4.1-Flash",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "tools": tools, "max_tokens": 4, "stream": True, "temperature": 0,
        "stream_options": {"include_usage": True}}
HDRS = ["Server", "Via", "X-Amz-Cf-Pop", "X-Cache", "L-VIA", "L-VERSION", "L-Request-Id",
        "X-Ds-Trace-Id", "X-Oneapi-Request-Id"]

def one(idx, phase, gap):
    req = urllib.request.Request(BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(BODY).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
        method="POST")
    t0 = time.time()
    rec = {"i": idx, "phase": phase, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "prompt_sha": prompt_sha}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
            rec["status"] = r.status
            rec["headers"] = {h: r.headers.get(h) for h in HDRS}
            usage = None; last = {}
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
                if j.get("id") or j.get("model") or j.get("system_fingerprint"):
                    last = j
            u = usage or {}
            rec["prompt_tokens"] = u.get("prompt_tokens")
            rec["hit"] = u.get("prompt_cache_hit_tokens")
            rec["miss"] = u.get("prompt_cache_miss_tokens")
            rec["resp_id"] = last.get("id")
            rec["upstream_model"] = last.get("model")
            rec["fingerprint"] = last.get("system_fingerprint")
    except urllib.error.HTTPError as e:
        rec["status"] = e.code
        rec["error"] = e.read()[:300].decode("utf-8", "replace")
    except Exception as e:
        rec["status"] = -1
        rec["error"] = repr(e)[:300]
    rec["elapsed_ms"] = round((time.time() - t0) * 1000)
    rec["gap_s"] = gap
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    pt = rec.get("prompt_tokens") or 0
    hit = rec.get("hit") or 0
    rate = hit / pt * 100 if pt else 0
    flag = "MISS" if rate < 50 else "hit "
    print(f"{flag} #{idx:03d} st={rec['status']} prompt={pt} hit={hit} rate={rate:5.1f}% "
          f"node={rec.get('headers',{}).get('L-VIA')} fp={str(rec.get('fingerprint'))[:8]}", flush=True)
    return rate

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    print("prompt_sha", prompt_sha, "chars", len(system), len(user), "tools", len(tools), flush=True)
    rates = []
    for i in range(1, 6):
        one(i, "W", 0.5); time.sleep(0.5)
    miss = 0
    for i in range(6, 56):
        rate = one(i, "M", 0.5); time.sleep(0.5)
        rates.append(rate)
        if rate < 50:
            miss += 1
    print(f"SUMMARY n={len(rates)} miss={miss} rate={miss/len(rates)*100:.1f}% "
          f"avg_hit={sum(rates)/len(rates):.2f}%", flush=True)

main()
