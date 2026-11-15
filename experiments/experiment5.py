import json, time, hashlib, urllib.request, urllib.error, os, random

OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp5.jsonl"))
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

def load_env_key(path=os.environ.get("DEEPSEEK_ENV_FILE", os.path.join(os.path.expanduser("~"), ".hermes", ".env"))):
    if os.environ.get("DEEPSEEK_API_KEY"):
        return os.environ["DEEPSEEK_API_KEY"]
    for line in open(path, encoding="utf-8"):
        s = line.strip()
        if s.startswith("DEEPSEEK_API_KEY="):
            return s.split("=", 1)[1].strip().strip('"').strip("'")
    return None

STA_BASE, STA_KEY = load_cfg_provider(os.environ.get("EXP_PROVIDER", "cdn.sta1n.cn"))
OFF_KEY = load_env_key()
assert STA_BASE and STA_KEY and OFF_KEY
ROUTES = {
    "sta1n": (STA_BASE.rstrip("/") + "/chat/completions", STA_KEY),
    "official": ("https://api.deepseek.com/chat/completions", OFF_KEY),
}

rnd = random.Random(987654321)
words = ["alpha", "beta", "gamma", "delta", "cache", "prefix", "channel", "bucket", "shard",
         "account", "profile", "buffer", "window", "segment", "ledger", "vector", "trace",
         "token", "router", "session", "stream", "context", "relay", "payload", "header"]
def block(n):
    return " ".join(rnd.choice(words) for _ in range(n))

system = ("You are an A/B cache stability harness. Read silently.\n" + block(3500))
user = ("Synthetic log. Reply with exactly ACK.\n" + block(69000) + "\nEND. Reply exactly ACK.")
tools = [{"type": "function", "function": {"name": f"tool_{i}",
          "description": "Synthetic diagnostic tool. " + block(35),
          "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                        "query": {"type": "string"}}, "required": ["path"]}}} for i in range(20)]
BODY = {"model": "deepseek-flash" if False else "[Cloud]DeepSeek-V4.1-Flash",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "tools": tools, "max_tokens": 4, "stream": True, "temperature": 0,
        "stream_options": {"include_usage": True}}
prompt_sha = hashlib.sha256((system + "\x00" + user + "\x00" + json.dumps(tools)).encode()).hexdigest()[:12]
HDRS = ["Server", "Via", "X-Amz-Cf-Pop", "L-VIA", "L-VERSION", "L-Request-Id", "X-Ds-Trace-Id",
        "X-Oneapi-Request-Id", "x-ds-trace-id"]

def one(route, model, idx, phase):
    url, key = ROUTES[route]
    body = dict(BODY); body["model"] = model
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    rec = {"route": route, "i": idx, "phase": phase, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "prompt_sha": prompt_sha, "model": model}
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
            rec["fingerprint"] = last.get("system_fingerprint")
    except urllib.error.HTTPError as e:
        rec["status"] = e.code; rec["error"] = e.read()[:300].decode("utf-8", "replace")
    except Exception as e:
        rec["status"] = -1; rec["error"] = repr(e)[:300]
    rec["elapsed_ms"] = round((time.time() - t0) * 1000)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    pt = rec.get("prompt_tokens") or 0; hit = rec.get("hit") or 0
    rate = hit / pt * 100 if pt else 0
    print(f"{'MISS' if rate < 50 else 'hit '} {route:8s} #{idx:03d} {phase} st={rec['status']} "
          f"prompt={pt} hit={hit} rate={rate:5.1f}% node={rec.get('headers',{}).get('L-VIA')}", flush=True)
    return rate

def run(route, model, n):
    for i in range(1, 4):
        one(route, model, i, "W"); time.sleep(0.5)
    rates = []
    for i in range(4, 4 + n):
        rates.append(one(route, model, i, "M")); time.sleep(0.5)
    miss = sum(1 for r in rates if r < 50)
    print(f"SUMMARY {route} n={len(rates)} miss={miss} rate={miss/len(rates)*100:.1f}% "
          f"avg_hit={sum(rates)/len(rates):.2f}%", flush=True)

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    print("prompt_sha", prompt_sha, "chars", len(system), len(user), "tools", len(tools), flush=True)
    run("sta1n", "[Cloud]DeepSeek-V4.1-Flash", 40)
    run("official", "deepseek-flash", 40)

main()
