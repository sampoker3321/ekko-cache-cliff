#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Analyze one request / cache miss by joining:
  - probe log: request, body, resp records
  - SQLite: session_usage (token usage / hit rate)

Usage:
  python analyze_miss.py --time 15:38:45
  python analyze_miss.py --time 16:46:32 --date 2026-11-12
  python analyze_miss.py --rid mwd8l35okfwyvc

Time is local (UTC+8 on this machine). Probe log timestamps are UTC.
session_usage.created_at is the COMPLETION time; request start = created_at - api_duration.
"""

import argparse
import datetime
import json
import os
import sys

_HOME = os.path.expanduser("~")
LOG = os.path.join(_HOME, ".hermes-web-ui", "logs", "cache-debug.log")
DB = os.path.join(_HOME, ".hermes-web-ui", "hermes-web-ui.db")


def load_probe():
    reqs, bodies, resps = [], [], {}
    if not os.path.exists(LOG):
        print(f"note: probe log not found ({LOG}); analyzing DB usage only.", file=sys.stderr)
        return reqs, {}, resps
    with open(LOG, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            kind = r.get("kind")
            if kind == "body":
                try:
                    r["_t"] = datetime.datetime.fromisoformat(
                        r["ts"].replace("Z", "+00:00")).timestamp()
                except Exception:
                    pass
                bodies.append(r)
            elif kind == "resp":
                resps[r.get("rid")] = r
            elif not kind:
                try:
                    r["_t"] = datetime.datetime.fromisoformat(
                        r["ts"].replace("Z", "+00:00")).timestamp()
                except Exception:
                    continue
                reqs.append(r)
    reqs.sort(key=lambda r: r["_t"])

    # previous static prefix per sessionKey (body records are written in request order)
    last_static = {}
    for b in bodies:
        sk = b.get("sessionKey") or ""
        b["_prev_static"] = last_static.get(sk)
        last_static[sk] = b.get("staticHash")
    body_by_rid = {b.get("rid"): b for b in bodies if b.get("rid")}

    # previous tools/system per route key
    last_tools, last_sys = {}, {}
    for r in reqs:
        k = r.get("key")
        r["_prev_tools"] = last_tools.get(k)
        r["_prev_sys"] = last_sys.get(k)
        last_tools[k] = r.get("toolsHash")
        last_sys[k] = r.get("systemHash")
    return reqs, body_by_rid, resps


def match_req(reqs, start, model):
    cand = [r for r in reqs if abs(r["_t"] - start) < 2.0 and r.get("model") == model]
    return min(cand, key=lambda r: abs(r["_t"] - start)) if cand else None


def fmt_ts(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def analyze_row(con, reqs, body_by_rid, resps, row, req=None):
    ts, prov, model, i, h, w, out, cost, dur = row
    tot = i + h + w
    start = ts / 1000 - (dur or 0)
    rate = h / tot * 100 if tot else 0
    if req is None:
        req = match_req(reqs, start, model)
    body = body_by_rid.get(req.get("rid")) if req else None
    resp = resps.get(req.get("rid")) if req else None

    # previous usage on the same provider+model
    prev = con.execute("""
        SELECT created_at,input_tokens,cache_read_tokens,cache_write_tokens,api_duration
        FROM session_usage WHERE provider=? AND model=? AND created_at<?
        ORDER BY created_at DESC LIMIT 1
    """, (prov, model, ts)).fetchone()
    prev_ctx = (prev[1] + prev[2] + prev[3]) if prev else None
    prev_rate = (prev[2] / prev_ctx * 100) if prev_ctx else None

    static_changed = bool(body and body.get("_prev_static") is not None
                          and body.get("_prev_static") != body.get("staticHash"))
    tools_changed = bool(req and req.get("_prev_tools") is not None
                         and req.get("_prev_tools") != req.get("toolsHash"))
    sys_changed = bool(req and req.get("_prev_sys") is not None
                       and req.get("_prev_sys") != req.get("systemHash"))
    compaction = bool(prev_ctx and tot < prev_ctx * 0.6)

    if rate >= 50:
        kind = "HIT"
    elif static_changed or tools_changed or sys_changed:
        kind = "LOCAL STATIC CHANGE (rebuild)"
    elif compaction:
        kind = "COMPACTION REBUILD"
    else:
        kind = "HOT-PREFIX MISS (local prefix stable -> upstream)"

    print("=" * 100)
    print(f"[{kind}]")
    print(f"usage   start={fmt_ts(start)}  end={fmt_ts(ts/1000)}  dur={dur:.2f}s")
    print(f"route   {prov}  {model}")
    print(f"tokens  ctx={tot}  hit={h}  rate={rate:.1f}%  out={out}  cost=${cost or 0:.6f}")
    if prev_ctx is not None:
        print(f"prev    ctx={prev_ctx}  rate={prev_rate:.1f}%")
    if req:
        print(f"request rid={req.get('rid')}  msgCount={req.get('msgCount')}  "
              f"fc={req.get('firstChangedMessage')}  systemLen={req.get('systemLen')}  "
              f"systemHash={req.get('systemHash')}  tools={req.get('toolCount')}/{req.get('toolsHash')}")
        print(f"changed system={sys_changed} tools={tools_changed}")
    else:
        print("request no matching probe record")
    if body:
        print(f"body    prevMsgCount={body.get('prevMsgCount')}  firstChanged={body.get('firstChanged')}  "
              f"fromEnd={body.get('changedFromEnd')}  "
              f"charOffset={body.get('charOffset')}/{body.get('totalChars')}")
        print(f"static  chars={body.get('staticChars')}  hash={body.get('staticHash')}  "
              f"prev={body.get('_prev_static')}  changed={static_changed}")
        print(f"first   role={body.get('firstChangedRole')}  len={body.get('firstChangedLen')}  "
              f"lastMsgLen={body.get('lastMsgLen')}")
    else:
        print("body    no transformed-body record for this rid")
    if resp:
        print(f"resp    status={resp.get('status')}  headers={resp.get('headers')}")
    else:
        print("resp    no response record")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--time", help="local time HH:MM:SS (or HH:MM)")
    ap.add_argument("--date", default=None, help="local date YYYY-MM-DD (default: today)")
    ap.add_argument("--rid", help="probe request rid")
    ap.add_argument("--window", type=int, default=20, help="seconds around --time")
    args = ap.parse_args()

    reqs, body_by_rid, resps = load_probe()
    if not os.path.exists(DB):
        print("DB not found:", DB)
        return 2
    import sqlite3
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)

    if args.rid:
        req = next((r for r in reqs if r.get("rid") == args.rid), None)
        if not req:
            print("rid not found in probe log:", args.rid)
            return 2
        start = req["_t"]
        rows = con.execute("""
            SELECT created_at,provider,model,input_tokens,cache_read_tokens,cache_write_tokens,
                   output_tokens,cost_usd,api_duration
            FROM session_usage WHERE created_at>=? AND created_at<=? ORDER BY created_at
        """, (int((start - 2) * 1000), int((start + 600) * 1000))).fetchall()
        row = None
        for r in rows:
            st = r[0] / 1000 - (r[8] or 0)
            if abs(st - start) < 2.0 and r[2] == req.get("model"):
                row = r
                break
        if not row:
            print("usage row not found for rid", args.rid)
            return 2
        analyze_row(con, reqs, body_by_rid, resps, row, req=req)
        return 0

    if not args.time:
        print("need --time HH:MM:SS or --rid")
        return 2
    hh, mm, ss = (args.time.split(":") + ["0"])[:3]
    date = args.date or datetime.date.today().strftime("%Y-%m-%d")
    t = datetime.datetime.strptime(f"{date} {hh}:{mm}:{ss}", "%Y-%m-%d %H:%M:%S").timestamp()
    lo, hi = int((t - args.window) * 1000), int((t + args.window + 60) * 1000)
    rows = con.execute("""
        SELECT created_at,provider,model,input_tokens,cache_read_tokens,cache_write_tokens,
               output_tokens,cost_usd,api_duration
        FROM session_usage WHERE created_at>=? AND created_at<=? ORDER BY created_at
    """, (lo, hi)).fetchall()
    if not rows:
        print("no usage rows near", args.time)
        return 0
    for row in rows:
        analyze_row(con, reqs, body_by_rid, resps, row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
