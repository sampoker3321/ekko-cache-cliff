#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ekko Studio / Hermes 适配器缓存探针注入（幂等）。

在 index.js 的 Let() 定义之后安装一个包装器，记录：
  - request：原始 Anthropic 请求的 system/tools/messages 指纹
  - body：转换后 OpenAI 请求的 messages 指纹、staticHash、firstChanged

日志写入：
  ~/.hermes-web-ui/logs/cache-debug.log

用法（在仓库根目录）：
  python patch-ekko-probes.py --check     # 只检查状态
  python patch-ekko-probes.py             # 备份并注入
  python patch-ekko-probes.py --remove    # 移除探针
  python patch-ekko-probes.py --file "D:\\path\\to\\index.js"

不传 --file 时按常见安装路径自动查找，也可用环境变量 EKKO_INDEX_JS 指定。
注入/移除后都需要重启 Ekko Studio 才会生效。
"""

import argparse
import datetime
import os
import shutil
import subprocess
import sys

ENV_BUNDLE = "EKKO_INDEX_JS"
START = "/*__ck_probe_v1_start__*/"
END = "/*__ck_probe_v1_end__*/"
# 适配不同 Studio 版本的压缩函数名：升级后名字会变，按锚点探测。
#   (锚点代码, 需要包装的转换函数名)
PROFILES = [
    ("function Rat(t,e,r=!1){", "Rat"),  # 2026-11-23 版
    ("function I7n(t){", "Let"),         # 2026-11-12 版
]


def pick_profile(text):
    """锚点唯一、且被包装的函数确实以 function 声明存在时才采用。"""
    for anchor, fn in PROFILES:
        if text.count(anchor) == 1 and text.count("function %s(" % fn) == 1:
            return anchor, fn
    return None

PROBE_JS = r'''/*__ck_probe_v1_start__*/
(()=>{try{
if(globalThis.__ckProbeInstalled)return;globalThis.__ckProbeInstalled=!0;
const fs=require("fs"),os=require("os"),path=require("path");
const LOG=path.join(os.homedir(),".hermes-web-ui","logs","cache-debug.log");
try{fs.mkdirSync(path.dirname(LOG),{recursive:!0})}catch(_){}
const hash=s=>{let h=2166136261>>>0;for(let i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,16777619)>>>0}return h.toString(16).padStart(8,"0")};
const prevReq=new Map(),prevBody=new Map();
const w=o=>{try{fs.appendFileSync(LOG,JSON.stringify(o)+"\n")}catch(_){}};
const firstChanged=(prev,cur)=>{if(!prev)return null;const n=Math.min(prev.length,cur.length);for(let i=0;i<n;i++)if(prev[i]!==cur[i])return i;return prev.length!==cur.length?n:null};
const orig=__FN__;
__FN__=function(t,e,r){const out=orig(t,e,r);try{
const rid=Date.now().toString(36)+Math.random().toString(36).slice(2,8);
const msgs=Array.isArray(t?.messages)?t.messages:[];
const sys=typeof t?.system==="string"?t.system:JSON.stringify(t?.system||"");
const tools=JSON.stringify(t?.tools||[]);
const key=[e?.provider,e?.model,t?.apiMode,e?.baseUrl,e?.agentSessionId,e?.chatSessionId].join("|");
const mh=msgs.map(m=>hash(JSON.stringify(m)));
const fc=firstChanged(prevReq.get(key),mh);prevReq.set(key,mh);
w({ts:new Date().toISOString(),rid,key,model:e?.model,msgCount:msgs.length,toolCount:Array.isArray(t?.tools)?t.tools.length:0,systemLen:sys.length,systemHash:hash(sys),toolsHash:hash(tools),messagesHash:hash(mh.join("")),firstChangedMessage:fc,systemHead100:sys.slice(0,100)});
const bm=Array.isArray(out?.messages)?out.messages:[];
const sk=[e?.agentSessionId,e?.provider,e?.model].join("|");
const bh=bm.map(m=>hash(JSON.stringify(m)));
const prev=prevBody.get(sk);
const fi=firstChanged(prev,bh);prevBody.set(sk,bh);
let total=0,off=0;
for(let i=0;i<bm.length;i++){const l=JSON.stringify(bm[i]).length;total+=l;if(fi!=null&&i<fi)off+=l}
const first=JSON.stringify(bm[0]||"");
w({kind:"body",ts:new Date().toISOString(),rid,sessionKey:sk,model:out?.model,msgCount:bm.length,prevMsgCount:prev?prev.length:null,firstChanged:fi,changedFromEnd:prev&&fi!=null?prev.length-fi:null,charOffset:off,totalChars:total,staticChars:first.length,staticHash:hash(first+JSON.stringify(out?.tools||[])),firstChangedRole:fi!=null?bm[fi]?.role||null:null,firstChangedLen:fi!=null?JSON.stringify(bm[fi]).length:null,lastMsgLen:bm.length?JSON.stringify(bm[bm.length-1]).length:0});
}catch(_){}
return out};
}catch(_){}})();
/*__ck_probe_v1_end__*/
'''


def candidate_bundles():
    roots = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        v = os.environ.get(env)
        if v:
            roots += [
                os.path.join(v, "Hermes Studio", "Ekko Studio"),
                os.path.join(v, "Hermes Studio"),
                os.path.join(v, "Ekko Studio"),
            ]
    roots += [
        r"E:\Hermes Studio\Ekko Studio",
        r"E:\Program Files (x86)\Hermes Studio\Ekko Studio",
        r"D:\Hermes Studio\Ekko Studio",
        r"D:\Program Files (x86)\Hermes Studio\Ekko Studio",
    ]
    seen = set()
    for root in roots:
        p = os.path.join(root, "resources", "webui", "dist", "server", "index.js")
        if p not in seen:
            seen.add(p)
            yield p


def find_bundle():
    env = os.environ.get(ENV_BUNDLE)
    if env:
        return os.path.abspath(env)
    for p in candidate_bundles():
        if os.path.isfile(p):
            return p
    return None


def read_text(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def state(text):
    has_start = START in text
    has_end = END in text
    installed = "globalThis.__ckProbeInstalled" in text
    if has_start and has_end:
        return "PATCHED"
    if has_start or has_end or installed:
        return "PARTIAL"
    return "CLEAN"


def remove_probe(text):
    i = text.index(START)
    j = text.index(END, i) + len(END)
    if text.startswith("\n", j):
        j += 1
    return text[:i] + text[j:]


def main():
    ap = argparse.ArgumentParser(description="Install/remove Ekko Studio cache probes in index.js")
    ap.add_argument("--file", default=None, help="path to dist/server/index.js (auto-detected if omitted)")
    ap.add_argument("--check", action="store_true", help="only check probe state")
    ap.add_argument("--remove", action="store_true", help="remove the probes")
    args = ap.parse_args()

    if args.file:
        path = os.path.abspath(args.file)
    else:
        path = find_bundle()
    if not path or not os.path.isfile(path):
        print("ERROR: bundle not found.")
        print("请用 --file 指定 index.js，或设置环境变量 %s。" % ENV_BUNDLE)
        print("已尝试的候选路径：")
        for p in candidate_bundles():
            print("  " + p)
        return 2

    text = read_text(path)
    st = state(text)
    print("STATE: %s" % st)

    if args.check:
        return 0 if st == "PATCHED" else 1

    if st == "PARTIAL":
        print("ERROR: bundle 里只有部分探针标记，拒绝自动修改。请检查或从备份恢复。")
        return 2

    if args.remove:
        if st == "CLEAN":
            print("探针未安装，无需移除。")
            return 0
        new_text = remove_probe(text)
    else:
        if st == "PATCHED":
            print("ALREADY_INSTALLED")
            return 0
        profile = pick_profile(text)
        if profile is None:
            print("ERROR: 没有找到匹配的注入锚点，bundle 版本可能已变化。")
            for a, f in PROFILES:
                print("  %-26s wraps %-4s -> anchor=%d, fn=%d"
                      % (a, f, text.count(a), text.count("function %s(" % f)))
            return 2
        anchor, fn_name = profile
        print("profile: %s -> wraps %s()" % (anchor, fn_name))
        probe_js = PROBE_JS.replace("__FN__", fn_name)
        new_text = text.replace(anchor, probe_js + anchor, 1)

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    action = "probes" if not args.remove else "probes-remove"
    backup = "%s.bak-before-%s-%s" % (path, action, ts)
    shutil.copy2(path, backup)
    print("backup: %s" % backup)
    write_text(path, new_text)

    node = shutil.which("node")
    if node:
        r = subprocess.run([node, "--check", path], capture_output=True, text=True)
        if r.returncode != 0:
            print("ERROR: node --check failed, restoring backup")
            print(r.stdout)
            print(r.stderr)
            shutil.copy2(backup, path)
            return 3
        print("node --check: OK")
    else:
        print("WARN: node not found, skipped syntax check")

    print("PROBES_REMOVED" if args.remove else "PROBES_INSTALLED")
    print("日志：~/.hermes-web-ui/logs/cache-debug.log")
    print("重启 Ekko Studio 后生效。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
