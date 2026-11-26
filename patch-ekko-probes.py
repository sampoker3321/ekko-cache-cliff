#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ekko Studio / Hermes 适配器缓存探针注入（幂等）。

在 index.js 里安装包装器，记录两类请求的前缀指纹：

  1. Claude Code 路径：包装 Rat()（Anthropic → chat_completions）
     - request：原始 Anthropic 请求的 system/tools/messages 指纹
     - body：转换后 OpenAI 请求的 messages 指纹、staticHash、firstChanged
  2. Codex 路径：包装 Aat()（Responses → chat_completions）
     - codex：instructions/tools/additional_tools/input 指纹，逐项类型分布，
              以及 input 里 tool_search_output 的条数与字符数（工具集抖动）
     - codexbody：转换后 messages 的 firstChanged，是否被压成
              「Loaded deferred tools: …」占位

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
START = "/*__ck_probe_v2_start__*/"
END = "/*__ck_probe_v2_end__*/"
# 旧版（只有 Claude 路径）的标记，重新安装时先清掉
LEGACY = [("/*__ck_probe_v1_start__*/", "/*__ck_probe_v1_end__*/")]

# 各路径的接缝函数。升级后压缩名会变，按锚点代码探测。
#   (锚点代码, 需要包装的函数名, 路径标签)
PROFILES = [
    ("function Rat(t,e,r=!1){", "Rat", "claude"),  # Claude Code: Anthropic → chat_completions
    ("function I7n(t){", "Let", "claude"),         # 2026-11-12 版
]
# Codex 路径单独处理：存在才包，不存在不影响 Claude 探针。
CODEX_ANCHOR = ("function Aat(t,e,r=!1){", "Aat")


def pick_profile(text):
    """锚点唯一、且被包装的函数确实以 function 声明存在时才采用。"""
    for anchor, fn, tag in PROFILES:
        if text.count(anchor) == 1 and text.count("function %s(" % fn) == 1:
            return anchor, fn
    return None


def pick_codex(text):
    anchor, fn = CODEX_ANCHOR
    if text.count(anchor) == 1 and text.count("function %s(" % fn) == 1:
        return anchor, fn
    return None


PROBE_JS = r'''/*__ck_probe_v2_start__*/
(()=>{try{
if(globalThis.__ckProbeInstalled)return;globalThis.__ckProbeInstalled=!0;
const fs=require("fs"),os=require("os"),path=require("path");
const LOG=path.join(os.homedir(),".hermes-web-ui","logs","cache-debug.log");
try{fs.mkdirSync(path.dirname(LOG),{recursive:!0})}catch(_){}
const hash=s=>{let h=2166136261>>>0;for(let i=0;i<s.length;i++){h^=s.charCodeAt(i);h=Math.imul(h,16777619)>>>0}return h.toString(16).padStart(8,"0")};
const prevReq=new Map(),prevBody=new Map();
const w=o=>{try{fs.appendFileSync(LOG,JSON.stringify(o)+"\n")}catch(_){}};
const firstChanged=(prev,cur)=>{if(!prev)return null;const n=Math.min(prev.length,cur.length);for(let i=0;i<n;i++)if(prev[i]!==cur[i])return i;return prev.length!==cur.length?n:null};
const dump=(rid,tag,o)=>{try{
const DUMPSW=path.join(os.homedir(),".hermes-web-ui","cache-dump","ENABLED");
if(!process.env.CK_DUMP&&!fs.existsSync(DUMPSW))return;
const dd=path.join(os.homedir(),".hermes-web-ui","cache-dump");
fs.mkdirSync(dd,{recursive:!0});
const seen=new WeakSet();
const s=JSON.stringify(o,(k,v)=>{if(v&&typeof v=="object"){if(seen.has(v))return"[circular]";seen.add(v)}return v});
if(!s||s.length>=32e6)return;
fs.writeFileSync(path.join(dd,rid+"-"+tag+".json"),s);
}catch(_){}};
__CLAUDE_WRAPPER__
__CODEX_WRAPPER__
}catch(_){}})();
/*__ck_probe_v2_end__*/
'''

CLAUDE_WRAPPER = r'''const origReq=__FN__;
__FN__=function(t,e,r){const out=arguments.length>=3?origReq(t,e,r):origReq(t,e);try{
const rid=Date.now().toString(36)+Math.random().toString(36).slice(2,8);
const msgs=Array.isArray(t?.messages)?t.messages:[];
const sys=typeof t?.system==="string"?t.system:JSON.stringify(t?.system||"");
const tools=JSON.stringify(t?.tools||[]);
const key=[e?.provider,e?.model,t?.apiMode,e?.baseUrl,e?.agentSessionId,e?.chatSessionId].join("|");
const mh=msgs.map(m=>hash(JSON.stringify(m)));
const fc=firstChanged(prevReq.get(key),mh);prevReq.set(key,mh);
w({ts:new Date().toISOString(),kind:"req",route:"claude",rid,key,model:e?.model,msgCount:msgs.length,toolCount:Array.isArray(t?.tools)?t.tools.length:0,systemLen:sys.length,systemHash:hash(sys),toolsHash:hash(tools),messagesHash:hash(mh.join("")),firstChangedMessage:fc,systemHead100:sys.slice(0,100)});
const bm=Array.isArray(out?.messages)?out.messages:[];
const sk=[e?.agentSessionId,e?.provider,e?.model].join("|");
const bh=bm.map(m=>hash(JSON.stringify(m)));
const prev=prevBody.get(sk);
const fi=firstChanged(prev,bh);prevBody.set(sk,bh);
let total=0,off=0;
for(let i=0;i<bm.length;i++){const l=JSON.stringify(bm[i]).length;total+=l;if(fi!=null&&i<fi)off+=l}
const first=JSON.stringify(bm[0]||"");
w({kind:"body",route:"claude",ts:new Date().toISOString(),rid,sessionKey:sk,model:out?.model,msgCount:bm.length,prevMsgCount:prev?prev.length:null,firstChanged:fi,changedFromEnd:prev&&fi!=null?prev.length-fi:null,charOffset:off,totalChars:total,staticChars:first.length,staticHash:hash(first+JSON.stringify(out?.tools||[])),firstChangedRole:fi!=null?bm[fi]?.role||null:null,firstChangedLen:fi!=null?JSON.stringify(bm[fi]).length:null,lastMsgLen:bm.length?JSON.stringify(bm[bm.length-1]).length:0});
dump(rid,"req",{ts:new Date().toISOString(),route:"claude",rid,key,request:t});
dump(rid,"out",{ts:new Date().toISOString(),route:"claude",rid,model:out?.model,converted:out});
}catch(_){}
return out};
'''

CODEX_WRAPPER = r'''const prevCodex=new Map();
const origCodex=__CFN__;
__CFN__=function(t,e,r){const out=arguments.length>=3?origCodex(t,e,r):origCodex(t,e);try{
const rid=Date.now().toString(36)+Math.random().toString(36).slice(2,8);
const instr=typeof t?.instructions=="string"?t.instructions:JSON.stringify(t?.instructions||"");
const items=Array.isArray(t?.input)?t.input:typeof t?.input=="string"?[]:Array.isArray(t?.input?.items)?t.input.items:[];
const types={};
let tsoCount=0,tsoChars=0,tsoTools=0;
const ih=items.map(m=>{const ty=m?.type||(m?.role?"message":"?");types[ty]=(types[ty]||0)+1;
if(ty==="tool_search_output"){tsoCount++;tsoChars+=JSON.stringify(m).length;tsoTools+=Array.isArray(m?.tools)?m.tools.length:0}
return hash(JSON.stringify(m))});
const toolsTop=Array.isArray(t?.tools)?t.tools:[];
const addl=Array.isArray(t?.additional_tools)?t.additional_tools:[];
const ns=[];for(let x of toolsTop)if(x?.type==="namespace")ns.push(String(x.name||""));
// Codex 每次请求带 prompt_cache_key（等于 thread id），优先用它做会话键，
// 避免多个 Codex 会话共用同一 provider/model 基线而误判「纯追加」。
const sk=[t?.prompt_cache_key||t?.metadata?.session_id||e?.agentSessionId||e?.chatSessionId||e?.runId||"",e?.provider||"",e?.model||t?.model||""].join("|");
// 两个基线：会话级（只看 input 项，跨工具集连续）与「同工具集」级。
// 前者回答「items 是否纯追加」，后者回答「同一前缀是否被工具变更打断」。
const prevI=prevCodex.get(sk);
const fiItem=firstChanged(prevI,ih);prevCodex.set(sk,ih);
const th=hash(JSON.stringify(toolsTop)),ah=hash(JSON.stringify(addl));
const prevT=prevCodex.get(sk+"#tools");
const toolsChanged=!!prevT&&(prevT.th!==th||prevT.ah!==ah||prevT.ih!==hash(instr));
prevCodex.set(sk+"#tools",{th,ah,ih:hash(instr)});
const pk=sk+"#"+th+ah;
const prevP=prevCodex.get(pk);
const fp=firstChanged(prevP,ih);prevCodex.set(pk,ih);
w({ts:new Date().toISOString(),kind:"codex",route:"codex",rid,sessionKey:sk,model:e?.model||t?.model,instrLen:instr.length,instrHash:hash(instr),inputCount:items.length,itemHash:hash(ih.join("")),firstChangedItem:fiItem,prevItemCount:prevI?prevI.length:null,firstChangedItemSameTools:fp,prevItemCountSameTools:prevP?prevP.length:null,toolsChanged,itemTypes:Object.keys(types).sort().map(k=>k+":"+types[k]).join(","),lastItemType:items.length?(items[items.length-1]?.type||"msg"):null,toolsCount:toolsTop.length,toolsHash:th,addlCount:addl.length,addlHash:ah,namespaceCount:ns.length,namespaceHead:ns.slice(0,4).join(","),tsoCount,tsoChars,tsoTools,stream:!!r});
const bm=Array.isArray(out?.messages)?out.messages:[];
const bh=bm.map(m=>hash(JSON.stringify(m)));
const pb=prevCodex.get(sk+"#body");
const fi=firstChanged(pb,bh);prevCodex.set(sk+"#body",bh);
const last=bm.length?bm[bm.length-1]:null;
const lastTxt=typeof last?.content=="string"?last.content:JSON.stringify(last?.content||"");
w({kind:"codexbody",route:"codex",ts:new Date().toISOString(),rid,sessionKey:sk,model:out?.model,msgCount:bm.length,prevMsgCount:pb?pb.length:null,firstChanged:fi,changedFromEnd:pb&&fi!=null?pb.length-fi:null,staticHash:hash(JSON.stringify(bm[0]||"")+JSON.stringify(out?.tools||[])),outTools:Array.isArray(out?.tools)?out.tools.length:0,lastRole:last?.role||null,lastLen:lastTxt.length,deferredStub:lastTxt.startsWith("Loaded deferred tools"),lastHead:lastTxt.slice(0,120)});
dump(rid,"resp-req",{ts:new Date().toISOString(),route:"codex",rid,key:sk,request:t});
dump(rid,"resp-out",{ts:new Date().toISOString(),route:"codex",rid,model:out?.model,converted:out});
}catch(_){}
return out};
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
    if START in text and END in text:
        return "PATCHED"
    if START in text or END in text:
        return "PARTIAL"
    for s, e in LEGACY:
        if s in text and e in text:
            return "LEGACY"
        if s in text or e in text:
            return "PARTIAL"
    if "globalThis.__ckProbeInstalled" in text:
        return "PARTIAL"
    return "CLEAN"


def remove_block(text, start_mark, end_mark):
    i = text.index(start_mark)
    j = text.index(end_mark, i) + len(end_mark)
    if text.startswith("\n", j):
        j += 1
    return text[:i] + text[j:]


def remove_probe(text):
    if START in text and END in text:
        text = remove_block(text, START, END)
    for s, e in LEGACY:
        if s in text and e in text:
            text = remove_block(text, s, e)
    return text


def build_probe(text):
    profile = pick_profile(text)
    if profile is None:
        return None, "claude"
    anchor, fn_name = profile
    codex = pick_codex(text)
    claude_js = CLAUDE_WRAPPER.replace("__FN__", fn_name)
    if codex:
        codex_js = CODEX_WRAPPER.replace("__CFN__", codex[1])
        target_anchor = codex[0]
        tag = "claude+codex（%s + %s）" % (fn_name, codex[1])
    else:
        codex_js = ""
        target_anchor = anchor
        tag = "claude（%s，未找到 Codex 接缝）" % fn_name
    js = PROBE_JS.replace("__CLAUDE_WRAPPER__", claude_js).replace("__CODEX_WRAPPER__", codex_js)
    return (target_anchor, js), tag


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
        # 旧版（v1，只有 Claude 路径）先拆掉再装新版
        if st == "LEGACY":
            text = remove_probe(text)
            print("legacy probe removed, reinstalling")
        built, tag = build_probe(text)
        if built is None:
            print("ERROR: 没有找到匹配的注入锚点，bundle 版本可能已变化。")
            for a, f, _ in PROFILES:
                print("  %-26s wraps %-4s -> anchor=%d, fn=%d"
                      % (a, f, text.count(a), text.count("function %s(" % f)))
            print("  %-26s wraps %-4s -> anchor=%d, fn=%d"
                  % (CODEX_ANCHOR[0], CODEX_ANCHOR[1],
                     text.count(CODEX_ANCHOR[0]), text.count("function %s(" % CODEX_ANCHOR[1])))
            return 2
        target_anchor, js = built
        print("profile: %s" % tag)
        new_text = text.replace(target_anchor, js + target_anchor, 1)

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
    print("请求体落盘：设置 CK_DUMP 或创建 ~/.hermes-web-ui/cache-dump/ENABLED")
    print("重启 Ekko Studio 后生效。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
