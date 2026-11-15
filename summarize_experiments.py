import json, os, glob, math, collections

D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")

def load(name):
    p = os.path.join(D, name)
    if not os.path.exists(p):
        return []
    out = []
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out

def wilson(k, n, z=1.96):
    if n == 0:
        return (0, 0)
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0, (c - h) * 100), min(100, (c + h) * 100))

def summarize(name, key_route=None):
    rows = load(name)
    if not rows:
        print(f"{name}: (no data)"); return
    groups = collections.defaultdict(list)
    for r in rows:
        route = r.get("route") or r.get("model") or "?"
        groups[route].append(r)
    for route, g in groups.items():
        meas = [r for r in g if r.get("phase") in ("M", "A", "B", "C", "B180", "C300", "W", "S", "T")]
        rates = []
        for r in meas:
            pt = r.get("prompt_tokens") or 0
            hit = r.get("hit") or 0
            if pt:
                rates.append(hit / pt * 100)
        miss = sum(1 for x in rates if x < 50)
        lo, hi = wilson(miss, len(rates))
        nodes = collections.Counter(str((r.get("headers") or {}).get("L-VIA")) for r in g)
        phases = collections.Counter(r.get("phase") for r in g)
        print(f"{name:16s} {str(route)[:28]:28s} n={len(rates):3d} miss={miss:2d} "
              f"rate={miss/len(rates)*100 if rates else 0:5.1f}% CI95=[{lo:.1f},{hi:.1f}] "
              f"nodes={len([k for k in nodes if k!='None'])} phases={dict(phases)}")

for f in ("exp1.jsonl", "exp2.jsonl", "exp5.jsonl", "exp6.jsonl"):
    summarize(f)
