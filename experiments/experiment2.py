import json, time, hashlib, urllib.request, urllib.error, os, random

CFG = os.environ.get("HERMES_CONFIG", os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml"))
OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp2.jsonl"))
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
user = ("Synthetic long log follows. Reply with exactly ACK.\n" + block(76000) + "\nEND. Reply with exactly: ACK")
prompt_sha = hashlib.sha256((system + "\x00" + user).encode()).hexdigest()[:16]

HDRS = ["Server", "Via", "X-Amz-Cf-Pop", "X-Cache", "L-VIA", "L-VERSION", "L-Request-Id",
        "X-Ds-Trace-Id", "X-Oneapi-Request-Id"]

def build(model, tail=None, stream=False):
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    if tail is not None:
        msgs.append({"role": "assistant", "content": "ACK"})
        msgs.append({"role": "user", "content": tail})
    b = {"model": model, "messages": msgs, "max_tokens": 4, "stream": stream, "temperature": 0}
    if stream:
        b["stream_options"] = {"include_usage": True}
    return b

def one(idx, phase, body):
    req = urllib.request.Request(
        BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"},
        method="POST")
    t0 = time.time()
    rec = {"i": idx, "phase": phase, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "prompt_sha": prompt_sha, "model": body["model"], "stream": body.get("stream", False)}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
            rec["status"] = r.status
            rec["headers"] = {h: r.headers.get(h) for h in HDRS}
            if body.get("stream"):
                usage = None
                for line in raw.decode("utf-8", "replace").splitlines():
                    if line.startswith("data:"):
                        s = line[5:].strip()
                        if s == "[DONE]":
                            continue
                        try:
                            j = json.loads(s)
                        except Exception:
                            continue
                        if isinstance(j.get("usage"), dict):
                            usage = j["usage"]
                rec["usage"] = usage
                last = {}
                for line in raw.decode("utf-8", "replace").splitlines():
                    if line.startswith("data:"):
                        s0 = line[5:].strip()
                        if s0 and s0 != "[DONE]":
                            try:
                                j0 = json.loads(s0)
                            except Exception:
                                continue
                            if j0.get("id") or j0.get("model") or j0.get("system_fingerprint"):
                                last = j0
                rec["resp_id"] = last.get("id")
                rec["upstream_model"] = last.get("model")
                rec["fingerprint"] = last.get("system_fingerprint")
                rec["prompt_tokens"] = (usage or {}).get("prompt_tokens")
                rec["hit"] = (usage or {}).get("prompt_cache_hit_tokens")
                rec["miss"] = (usage or {}).get("prompt_cache_miss_tokens")
            else:
                d = json.loads(raw)
                u = d.get("usage") or {}
                rec["prompt_tokens"] = u.get("prompt_tokens")
                rec["hit"] = u.get("prompt_cache_hit_tokens")
                rec["miss"] = u.get("prompt_cache_miss_tokens")
                rec["cached_tokens"] = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
                rec["resp_id"] = d.get("id")
                rec["upstream_model"] = d.get("model")
                rec["fingerprint"] = d.get("system_fingerprint")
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
    print(f"{phase} #{idx:02d} st={rec['status']} model={body['model'][:22]} stream={int(body.get('stream',False))} "
          f"prompt={pt} hit={hit} miss={rec.get('miss')} rate={hit/pt*100 if pt else 0:5.1f}% "
          f"node={rec.get('headers',{}).get('L-VIA')} cf={rec.get('headers',{}).get('X-Amz-Cf-Pop')}", flush=True)
    return rec

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    print("prompt_sha", prompt_sha, "chars", len(system), len(user), flush=True)
    i = 0
    for i in range(1, 6):            # A: warm 5x, 3s gap
        one(i, "A", build("[Cloud]DeepSeek-V4.1-Flash")); time.sleep(3)
    one(6, "M", build("deepseek-v4.1-flash"))          # cross-model alias
    time.sleep(3)
    one(7, "S", build("[Cloud]DeepSeek-V4.1-Flash", stream=True))  # streaming
    time.sleep(3)
    one(8, "T", build("[Cloud]DeepSeek-V4.1-Flash", tail="Continue. Reply ACK only."))
    time.sleep(3)
    time.sleep(180)                   # idle 3 min
    for i in range(9, 12):            # B: 3 after idle
        one(i, "B", build("[Cloud]DeepSeek-V4.1-Flash")); time.sleep(3)
    time.sleep(300)                   # idle 5 min
    for i in range(12, 14):           # C: 2 after 5 min idle
        one(i, "C", build("[Cloud]DeepSeek-V4.1-Flash")); time.sleep(3)

main()
