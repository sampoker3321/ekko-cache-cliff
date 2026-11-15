import json, time, hashlib, urllib.request, urllib.error, os, random

OUT = os.environ.get("EXP_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "exp7.jsonl"))
CFG = os.environ.get("HERMES_CONFIG", os.path.join(os.path.expanduser("~"), ".hermes", "config.yaml"))
os.makedirs(os.path.dirname(OUT), exist_ok=True)

def load(name):
    base = key = cur = None
    for line in open(CFG, encoding="utf-8"):
        s = line.strip()
        if s.startswith("- name:"):
            cur = s.split(":", 1)[1].strip()
        elif cur == name and s.startswith("base_url:"):
            base = s.split(":", 1)[1].strip()
        elif cur == name and s.startswith("api_key:"):
            key = s.split(":", 1)[1].strip()
    return base, key

BASE, KEY = load(os.environ.get("EXP_PROVIDER", "cdn.sta1n.cn"))
assert BASE and KEY

rnd = random.Random(555444333)
words = ["alpha", "beta", "gamma", "delta", "cache", "prefix", "channel", "bucket", "shard",
         "account", "profile", "buffer", "window", "segment", "ledger", "vector", "trace",
         "token", "router", "session", "stream", "context", "relay", "payload", "header"]
def block(n):
    return " ".join(rnd.choice(words) for _ in range(n))

system = ("You are a growing-conversation cache harness. Read silently.\n" + block(2500))
base_user = ("Synthetic conversation starts. Reply ACK.\n" + block(45000) + "\nSTART. Reply ACK.")
tools = [{"type": "function", "function": {"name": f"tool_{i}",
          "description": "Synthetic diagnostic tool. " + block(30),
          "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                         "required": ["path"]}}} for i in range(20)]

msgs = [{"role": "system", "content": system}, {"role": "user", "content": base_user}]

HDRS = ["L-VIA", "L-Request-Id", "X-Oneapi-Request-Id"]

def one(idx, phase):
    body = {"model": "[Cloud]DeepSeek-V4.1-Flash", "messages": msgs, "tools": tools,
            "max_tokens": 4, "stream": True, "temperature": 0,
            "stream_options": {"include_usage": True}}
    req = urllib.request.Request(BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    rec = {"i": idx, "phase": phase, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "msgCount": len(msgs), "prompt_chars": len(json.dumps(msgs))}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
            rec["status"] = r.status
            rec["headers"] = {h: r.headers.get(h) for h in HDRS}
            usage = None
            for line in raw.decode("utf-8", "replace").splitlines():
                if line.startswith("data:"):
                    s = line[5:].strip()
                    if s and s != "[DONE]":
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
    print(f"{'MISS' if rate < 50 else 'hit '} #{idx:02d} msgs={len(msgs)-2} st={rec['status']} "
          f"prompt={pt} hit={hit} rate={rate:5.1f}% node={rec.get('headers',{}).get('L-VIA')}", flush=True)

def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    for i in range(1, 31):
        one(i, "G")
        # append one assistant tool call + tool result (mimics adapter output for deepseek)
        msgs.append({"role": "assistant", "content": "ACK", "reasoning_content": "tool call",
                     "tool_calls": [{"id": f"call_{i}", "type": "function",
                                     "function": {"name": "tool_0", "arguments": json.dumps({"path": f"/tmp/{i}"})}}]})
        msgs.append({"role": "tool", "tool_call_id": f"call_{i}", "content": f"result {i}: " + block(8)})
        time.sleep(1)

main()
