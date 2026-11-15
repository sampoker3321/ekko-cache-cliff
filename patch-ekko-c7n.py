#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ekko Studio / Hermes 适配器 c7n() 缓存断崖修复补丁（幂等）。

背景见：缓存断崖修复说明-2026-11-12.md 第五章。
原始 c7n() 会把 messages 中任意位置的 role:"system" 消息抽出并前移合并，
导致尾部的环境更新/后台任务通知改变最前面的 system prompt，击穿前缀缓存。
本补丁只合并「开头连续」的 system 消息，后续 system 消息保留原位。

用法：
    python patch-ekko-c7n.py --check
    python patch-ekko-c7n.py
    python patch-ekko-c7n.py --file "D:\\path\\to\\index.js"

如果不传 --file，会按常见安装路径自动查找 index.js，也可用环境变量
EKKO_INDEX_JS 指定。
"""

import argparse
import datetime
import os
import shutil
import subprocess
import sys

ENV_BUNDLE = "EKKO_INDEX_JS"


def candidate_bundles():
    """按常见安装位置生成 index.js 候选路径。"""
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

# bundle 里的模板字面量内是真实换行符（0x0A 0x0A），不是转义文本
SEP = "\n\n"

OLD = (
    'function c7n(t){let e=[],r=[];for(let s of t)s?.role==="system"?e.push(s):r.push(s);'
    'if(e.length===0)return t;if(e.length===1){let s=e[0];return t[0]===s?t:[s,...r]}'
    'return[{role:"system",content:e.map(s=>typeof s.content=="string"?s.content:eR(s.content))'
    '.filter(Boolean).join(`' + SEP + '`)},...r]}'
)

NEW = (
    'function c7n(t){let e=[],i=0;while(i<t.length&&t[i]?.role==="system"){e.push(t[i]);i++}'
    'if(e.length<=1)return t;let r=t.slice(i);'
    'return[{role:"system",content:e.map(s=>typeof s.content==="string"?s.content:eR(s.content))'
    '.filter(Boolean).join(`' + SEP + '`)},...r]}'
)


def read_text(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def main():
    ap = argparse.ArgumentParser(description="Patch Ekko Studio c7n() system-message merge behavior")
    ap.add_argument("--file", default=None, help="path to dist/server/index.js (auto-detected if omitted)")
    ap.add_argument("--check", action="store_true", help="only check patch state")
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
    old_n = text.count(OLD)
    new_n = text.count(NEW)

    if new_n == 1 and old_n == 0:
        print("ALREADY_PATCHED")
        return 0
    if old_n != 1:
        print(f"UNKNOWN_STATE: old_matches={old_n}, new_matches={new_n}; refusing to patch")
        return 2
    if new_n != 0:
        print(f"UNKNOWN_STATE: both old and new present (old={old_n}, new={new_n}); refusing")
        return 2

    print("NEEDS_PATCH")

    if args.check:
        return 1

    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = f"{path}.bak-before-c7n-{ts}"
    shutil.copy2(path, backup)
    print(f"backup: {backup}")

    patched = text.replace(OLD, NEW, 1)
    write_text(path, patched)

    # 语法检查
    try:
        r = subprocess.run(["node", "--check", path], capture_output=True, text=True)
    except FileNotFoundError:
        print("WARN: node not found, skipped syntax check")
    else:
        if r.returncode != 0:
            print("ERROR: node --check failed, restoring backup")
            print(r.stdout)
            print(r.stderr)
            shutil.copy2(backup, path)
            return 3
        print("node --check: OK")

    print("PATCH_APPLIED")
    print("Restart Ekko Studio for the change to take effect.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
