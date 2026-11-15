import json, time, sqlite3, datetime, os

_HOME = os.path.expanduser("~")
LOG = os.path.join(_HOME, ".hermes-web-ui", "logs", "cache-debug.log")
DB = os.path.join(_HOME, ".hermes-web-ui", "hermes-web-ui.db")

if not os.path.exists(LOG):
    raise SystemExit(f"cache-debug.log not found: {LOG}\n"
                     "探针未安装或被 Studio 升级覆盖；先按监测工具说明第二节重新注入探针。")

reqs, body_by_rid, resp_by_rid = [], {}, {}
last_static = {}

def ingest(r):
    if r.get("kind") == "body":
        sk = r.get("sessionKey")
        prev = last_static.get(sk)
        sh = r.get("staticHash")
        r["_staticChanged"] = bool(prev is not None and prev != sh)
        last_static[sk] = sh
        body_by_rid[r.get("rid")] = r
    elif r.get("kind") == "resp":
        resp_by_rid[r.get("rid")] = r
    elif "kind" not in r:
        try:
            r["_t"] = datetime.datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).timestamp()
        except Exception:
            return
        reqs.append(r)

with open(LOG, encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            ingest(json.loads(line))
        except Exception:
            pass
offset = os.path.getsize(LOG)
last_usage = int(time.time() * 1000)

def tail_new():
    global offset
    try:
        with open(LOG, "rb") as f:
            f.seek(offset)
            data = f.read()
            offset = f.tell()
    except FileNotFoundError:
        return
    for line in data.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ingest(json.loads(line))
        except Exception:
            pass

def match_req(start, model):
    cand = [r for r in reqs if abs(r["_t"] - start) < 2.0 and r.get("model") == model]
    return min(cand, key=lambda r: abs(r["_t"] - start)) if cand else None

def main():
    global last_usage
    while True:
        tail_new()
        rows = []
        try:
            con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
            rows = con.execute("""
                SELECT created_at,provider,model,input_tokens,cache_read_tokens,cache_write_tokens,
                       cost_usd,api_duration
                FROM session_usage WHERE created_at>? ORDER BY created_at
            """, (last_usage,)).fetchall()
            con.close()
        except Exception:
            pass
        for ts, prov, model, i, h, w, c, dur in rows:
            last_usage = max(last_usage, ts)
            tot = i + h + w
            if tot <= 30000 or h / tot * 100 >= 50:
                continue
            start = ts / 1000 - (dur or 0)
            r = match_req(start, model)
            body = body_by_rid.get(r.get("rid")) if r else None
            if not body or body.get("prevMsgCount") is None:
                continue
            if body.get("_staticChanged"):
                continue
            try:
                con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
                prev = con.execute("""
                    SELECT created_at,input_tokens,cache_read_tokens,cache_write_tokens,api_duration
                    FROM session_usage WHERE provider=? AND model=? AND created_at<?
                    ORDER BY created_at DESC LIMIT 1
                """, (prov, model, ts)).fetchone()
                con.close()
            except Exception:
                prev = None
            if not prev:
                continue
            ptot = prev[1] + prev[2] + prev[3]
            prev_rate = prev[2] / ptot * 100 if ptot else 0
            prev_start = prev[0] / 1000 - (prev[4] or 0)
            gap = start - prev_start
            if prev_rate < 80:
                continue
            if ptot > 0 and tot < ptot * 0.6:
                continue
            resp = resp_by_rid.get(r.get("rid")) if r else None
            out = {
                "event": "TRUE_HOT_MISS",
                "time": datetime.datetime.fromtimestamp(start).strftime("%H:%M:%S"),
                "provider": prov, "model": model, "ctx": tot, "hit": h,
                "hit_pct": round(h / tot * 100, 1), "cost_usd": round(c or 0, 4),
                "gap_s": round(gap, 1), "prev_hit_pct": round(prev_rate, 1), "prev_ctx": ptot,
                "rid": r.get("rid") if r else None,
                "systemHash": r.get("systemHash") if r else None,
                "toolsHash": r.get("toolsHash") if r else None,
                "toolCount": r.get("toolCount") if r else None,
                "msgCount": r.get("msgCount") if r else None,
                "body": {k: body.get(k) for k in (
                    "prevMsgCount", "firstChanged", "changedFromEnd", "charOffset",
                    "totalChars", "staticChars", "staticHash", "firstChangedRole",
                    "firstChangedLen", "lastMsgLen")},
                "resp_status": resp.get("status") if resp else None,
                "resp_headers": resp.get("headers") if resp else None,
            }
            print(json.dumps(out, ensure_ascii=False), flush=True)
            return
        time.sleep(10)

main()
