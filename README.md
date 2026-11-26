# ekko-cache-cliff

**Ekko Studio / Hermes 适配器的 Claude Code 前缀缓存断崖：监测、复现与 `c7n` 修复。**

一次真实的排查记录：Claude Code 的请求经过 Hermes 适配器转成 OpenAI 格式后，命中率会从 99% 突然掉到 2%–7%，随后又恢复。根因不在上游缓存，而在适配器把对话中途的 `role:"system"` 消息搬到了最前面，导致整个前缀缓存失效。

仓库同时附带**请求级探针**（v2），覆盖 Claude Code 与 Codex 两条转换路径，可用来区分「本机前缀变化」「工具集变化」「上游热 miss」。

> 适用范围：本仓库的修复针对 **Ekko Studio / Hermes 的 `c7n()` 适配器**。根因与适配器实现相关，其他 agent 未必存在同样问题；排查方法（命中率、`staticHash`、`shapeHash`、消息位置）可以迁移。

---

## 现象

长期会话中，缓存命中率会毫无规律地掉到个位数：

```text
请求开始 15:38:45，完成 15:38:57
ctx 159,265   hit 6,016 (3.8%)
上一条      ctx 156,089   hit 99.7%
```

命中停在约 6k token，正好是旧 system prompt 的末尾；后面的 tools 和全部对话都要重算。一次 160k 上下文的整段 miss 约 $0.024（按 $0.15/M 估算）。

## 根因

Claude Code 会往 `messages` 里插入系统级消息，例如：

- 启动时的 `# Environment`；
- `cd` 切换目录时的 `# Environment update`；
- 后台任务完成时的 `[SYSTEM NOTIFICATION - NOT USER INPUT]`；
- 跨天时的 `The date has changed`。

Hermes 适配器的 `c7n()` 原本会把**所有** `role:"system"` 消息抽出来，移动到最前面并合并进 system prompt。于是一条发生在**尾部**的环境更新，会改变**最前面**的 system prompt，DeepSeek 的前缀缓存从 system prompt 末尾开始整段失效。

修复前的 `c7n()`：

```js
function c7n(t){
  let e=[], r=[];
  for (let s of t) s?.role === "system" ? e.push(s) : r.push(s);
  if (e.length === 0) return t;
  if (e.length === 1) { let s=e[0]; return t[0] === s ? t : [s, ...r]; }
  return [{ role:"system", content: e.map(...).join("\n\n") }, ...r];
}
```

修复后只合并**开头连续**的一段 system 消息，后续 system 消息保留原位：

```js
function c7n(t){
  let e=[], i=0;
  while (i < t.length && t[i]?.role === "system") { e.push(t[i]); i++; }
  if (e.length <= 1) return t;
  let r = t.slice(i);
  return [{ role:"system", content: e.map(...).join("\n\n") }, ...r];
}
```

## 验证

同一会话、同一个 `cd` 操作：

| 状态 | cd 后命中率 | miss token |
|---|---:|---:|
| 修复前 | **4.2%** | 131,191 |
| 修复后 | **99.7%** | **455** |

修复后 miss 只剩尾部新增的几百 token，不再整段重建。

## 快速开始

环境要求：

- Python 3.8+（所有 Python 脚本只用标准库）；
- Node.js（可选，用于补丁后的 `node --check` 和 `test-c7n.js`）；
- Ekko Studio / Hermes 安装目录。

### 1. 检查并应用补丁

```bash
python patch-ekko-c7n.py --check   # 只检查状态
python patch-ekko-c7n.py           # 备份并应用
```

脚本会自动查找常见安装路径；找不到时手动指定：

```bash
python patch-ekko-c7n.py --file "D:\path\to\index.js"
# 或
set EKKO_INDEX_JS=D:\path\to\index.js
```

**必须重启 Ekko Studio 才会生效。** 升级 Studio 会覆盖 `index.js`，升级后需要重新执行上面的命令。

补丁**按代码体匹配，不依赖函数名**（压缩后每个版本的名字都在变）：2026-11-12 版命中 `c7n()` 一处；2026-11-23 版命中 `Jos()`（Claude Code 路径）和 `qos()`（Codex 路径）两处，输出 `PATCH_APPLIED (2 block(s))` 属于正常。

回滚：把脚本生成的 `index.js.bak-before-c7n-<时间戳>` 覆盖回 `index.js`，再重启。

### 2. 注入探针（可选）

`analyze_miss.py` 和 `watch_hot_miss.py` 需要请求级日志。仓库提供了幂等注入脚本：

```bash
python patch-ekko-probes.py --check   # 只检查状态
python patch-ekko-probes.py           # 备份并注入
python patch-ekko-probes.py --remove  # 移除探针
```

探针同时覆盖两条转换路径（v2）：

**Claude Code 路径**（包装 `Rat()` / 旧版 `Let()`），记录：

- `kind:"req"`：原始 Anthropic 请求的 `system` / `tools` / `messages` 指纹；
- `kind:"body"`：转换后的 `messages`、`staticChars` / `staticHash`、`firstChanged`、`charOffset`。

**Codex 路径**（包装 `Aat()`，Responses → chat_completions），记录：

- `kind:"codex"`：`instructions` / 顶层 `tools` / `additional_tools` / `input` 的指纹；`input` 里每个 `type` 的条数（`message`、`function_call`、`function_call_output`、`tool_search_call`、`tool_search_output`、`reasoning`…），以及 `tool_search_output` 的**条数 / 字符数 / 内嵌工具数**；
- `firstChangedItem`：会话级「input 是否纯追加」；`firstChangedItemSameTools`：同一工具集内是否纯追加；`toolsChanged`：顶层 `tools` / `additional_tools` / `instructions` 这一发有没有变；
- `kind:"codexbody"`：转换后 `messages` 的 `firstChanged`、`staticHash`，以及 `deferredStub`——**上一条 tool 消息是否被压成 `Loaded deferred tools: …` 占位**（这是 Codex 侧「工具定义搬家」的直接证据）。

字段 `route` 区分 `claude` / `codex`。日志写入 `~/.hermes-web-ui/logs/cache-debug.log`。注入后需要**重启 Studio**。

脚本按锚点自动识别版本：2026-11-12 版包 `Let()`，2026-11-23 版包 `Rat()`（旧版的 `Let` 在新版已被飞书 SDK 的同名类占用，按名字包装会包错对象）；Codex 的 `Aat()` 存在才包，缺失不影响 Claude 探针。旧版 v1 探针会被自动识别为 `STATE: LEGACY` 并就地升级。

**请求体落盘**（可选、热开关，不需重启）：设置环境变量 `CK_DUMP=1`，或创建文件 `~/.hermes-web-ui/cache-dump/ENABLED`。落盘文件名 `<rid>-req.json` / `<rid>-out.json`（Claude）、`<rid>-resp-req.json` / `<rid>-resp-out.json`（Codex），单份超过 32MB 跳过。删除 `ENABLED` 即关闭。

> 探针不记录 `resp` 和 `usage`；响应状态与用量由监测脚本从 `hermes-web-ui.db` 读取。Codex 的 rollout JSONL 里 `cached_input_tokens` 常为 0（上游不回该字段），**不要**用它算命中率。

### 3. 单元测试（可选）

```bash
node test-c7n.js
```

会从已打补丁的 bundle 中提取 `c7n()`，验证四种消息排列和边界情况。

## 监测脚本

| 脚本 | 用途 |
|---|---|
| `analyze_miss.py` | 按时间或 rid 汇总 usage / 请求 / body / 响应，自动分类 HIT、静态前缀变化、压缩重建、上游热 miss |
| `watch_hot_miss.py` | 后台等待“真正的热 miss”（排除新 key、压缩、静态前缀变化） |
| `summarize_experiments.py` | 汇总 `results/exp*.jsonl` 的受控实验结果 |

```bash
python analyze_miss.py --time 15:38:45
python analyze_miss.py --rid mwd8l35okfwyvc
python watch_hot_miss.py
python summarize_experiments.py
```

> **探针依赖**：`analyze_miss.py` 和 `watch_hot_miss.py` 读取 `cache-debug.log`，该日志由 `patch-ekko-probes.py` 注入的探针生成。没有探针日志时，`analyze_miss.py` 会退化为只分析数据库用量（仍可看命中率），`watch_hot_miss.py` 会直接提示日志不存在。

## 受控实验

`experiments/` 下的脚本用于验证“稳定前缀下缓存是否可靠”。默认从 `~/.hermes/config.yaml` 读取 provider 配置，不会把密钥写入仓库。可用环境变量覆盖：

| 变量 | 作用 |
|---|---|
| `HERMES_CONFIG` | provider 配置文件路径，默认 `~/.hermes/config.yaml` |
| `EXP_PROVIDER` | provider 名称，默认 `cdn.sta1n.cn` |
| `EXP_OUT` | 输出 JSONL 路径，默认 `results/expN.jsonl` |
| `DEEPSEEK_API_KEY` | 官方 API Key（`experiment5.py` 用） |

```bash
python experiments/experiment6.py
python summarize_experiments.py
```

结果在 `results/`，包含原始响应头，便于复核。

## 仓库结构

```text
.
├── patch-ekko-c7n.py          # 幂等补丁（自动查找 bundle、备份、node --check）
├── patch-ekko-probes.py       # 幂等注入 / 移除请求级探针
├── test-c7n.js                # c7n 单元测试
├── analyze_miss.py            # 单条请求 / 断崖分析
├── watch_hot_miss.py          # 等待真正的热 miss
├── summarize_experiments.py   # 实验结果汇总
├── experiments/               # 受控实验脚本（exp1–exp7）
├── results/                   # 实验原始结果（JSONL）
├── 缓存断崖修复说明-2026-11-12.md
├── 监测工具说明-2026-11-12.md
└── README.md
```

## 已知限制

`c7n` 修复只解决“尾部 system 消息被前移”这一类断崖。以下情况仍会造成一次重建：

1. **工具集变化**：新增/移除工具、工具定义变化（例如 `Monitor` 的 timeout 描述在两次请求间翻转）都会改变 tools 前缀；
2. **开头 system 变化**：初始环境快照、日期切换、deferred tools 通知进入开头 system 块；
3. **压缩/会话重置**：上下文大幅下降；
4. **上游热 miss**：本机前缀稳定但 provider 侧缓存未命中，属于 best-effort 缓存的固有行为。

### Codex 侧：`tool_search` 的工具集抖动

`[features] tool_search = true` 的 Codex 会话（`wire_api = "responses"`）会周期性改变请求前缀，**这不是 c7n 能修的，也不是上游抖动**。实测（gpt-6.2-sol，单会话 79 发请求，总 prompt 9.5M）：

```text
input        cached     miss      hit
155,362     151,296    4,066   97.4%
160,449     133,888   26,561   83.4%   ← tool_search_output 载入工具
173,182      67,200  105,982   38.8%   ← 工具定义搬进 input
109,056           0  109,056    0.0%   ← 整段重建
 70,442      69,888      554   99.2%   ← 新前缀稳定后恢复
```

机制：`tool_search_output` 携带工具定义全文（实测 4 个工具 = 17.7k 字符 ≈ 2.9k token），Studio 的转换把它压成一行 `Loaded deferred tools: a, b, c`；下一轮 Codex 又把工具定义塞回顶层 `tools` 数组。**工具定义在 `tools` ↔ `input` 之间来回搬，每搬一次前缀就断一次**，幅度约 ±25k–30k token。

可控杠杆：

- 关掉 `tool_search`（工具常驻）：基础 prompt 固定多 2–3 万 token，但前缀不再抖；
- 减少该 run 的 `mcp_servers`：搬家的体积随之变小；
- 会话早期一次性载入全部要用的工具，避免在大上下文下逐个补。

判别用探针的 `kind:"codex"`：`tsoCount` / `tsoChars` 增长、`firstChangedItemSameTools` 停在 `prevItemCount`，且 `codexbody.deferredStub=true`，就是这一类。

判断方法：

| 现象 | 结论 |
|---|---|
| `staticHash` 变化、`firstChangedRole:"system"` | 本机 system 消息变化（本仓库修复目标） |
| `toolsHash` / `shapeHash` 变化 | 工具集或工具定义变化 |
| `staticHash` 不变、`firstChanged ≈ prevMsgCount`、`charOffset ≈ totalChars` | 本机前缀稳定 → 上游 |
| `resp.status` 500/429 | 中转站换通道/重试 |
| `route:"codex"` 且 `tsoCount` 增长、`firstChangedItemSameTools ≈ prevItemCountSameTools` | Codex `tool_search` 工具集抖动（见上节） |

## 文档

- [缓存断崖修复说明](缓存断崖修复说明-2026-11-12.md)：完整根因、证据、补丁与验证。
- [监测工具说明](监测工具说明-2026-11-12.md)：探针字段、配对口径、miss 分类与实验记录。

## 免责声明

- 补丁会修改 Ekko Studio 安装目录下的 `index.js`，请先确认已自动备份，或自行复制一份；
- 本仓库不包含任何 API Key，实验脚本从本机配置读取密钥；
- `results/` 中的响应头包含作者本机运行时的请求 ID，仅用于复核，不含凭证。

## 许可证

MIT License，见 [LICENSE](LICENSE)。
