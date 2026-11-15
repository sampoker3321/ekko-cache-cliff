// 单元验证 c7n()：从已打补丁的 Studio bundle 中提取函数并测试消息排列
// 用法：node test-c7n.js [index.js 路径]
// 不传路径时按常见安装位置自动查找，也可用环境变量 EKKO_INDEX_JS 指定。
const fs = require("fs");
const path = require("path");

function candidateBundles() {
  const roots = [];
  for (const env of ["ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"]) {
    if (process.env[env]) {
      roots.push(path.join(process.env[env], "Hermes Studio", "Ekko Studio"));
      roots.push(path.join(process.env[env], "Hermes Studio"));
      roots.push(path.join(process.env[env], "Ekko Studio"));
    }
  }
  roots.push(
    "E:\\Hermes Studio\\Ekko Studio",
    "E:\\Program Files (x86)\\Hermes Studio\\Ekko Studio",
    "D:\\Hermes Studio\\Ekko Studio",
    "D:\\Program Files (x86)\\Hermes Studio\\Ekko Studio"
  );
  return roots.map((r) => path.join(r, "resources", "webui", "dist", "server", "index.js"));
}

const BUNDLE =
  process.argv[2] ||
  process.env.EKKO_INDEX_JS ||
  candidateBundles().find((p) => fs.existsSync(p));
if (!BUNDLE) {
  console.error("FAIL: bundle not found. Pass index.js path as first argument or set EKKO_INDEX_JS.");
  process.exit(1);
}

const src = fs.readFileSync(BUNDLE, "utf8");
const start = src.indexOf("function c7n(");
const end = src.indexOf("function Let(", start);
if (start < 0 || end < 0) {
  console.error("FAIL: c7n not found in bundle");
  process.exit(1);
}
const fnSrc = src.slice(start, end);
const eR = (c) => (Array.isArray(c) ? c.map((x) => x.text).join("") : String(c));
// eslint-disable-next-line no-eval
const c7n = eval(`(${fnSrc.replace(/^function c7n/, "function")})`);

const S = (name) => ({ role: "system", content: [{ type: "text", text: name }] });
const U = (name) => ({ role: "user", content: name });
const A = (name) => ({ role: "assistant", content: name });

let failed = 0;
function check(name, cond, detail) {
  if (cond) {
    console.log(`PASS ${name}`);
  } else {
    failed++;
    console.log(`FAIL ${name} ${detail || ""}`);
  }
}

// 1) 顶层 system + 初始环境 + 对话 + 尾部通知
{
  const input = [S("S_top"), S("S_env"), U("U1"), A("A1"), S("S_notice")];
  const out = c7n(input);
  check("1 roles", out.map((m) => m.role).join(",") === "system,user,assistant,system", JSON.stringify(out.map((m) => m.role)));
  check("1 merged content", out[0].content === "S_top\n\nS_env", JSON.stringify(out[0].content));
  check("1 notice stays at tail", out[3] === input[4]);
  check("1 notice text intact", out[3].content[0].text === "S_notice");
}

// 2) 开头单个 system + 尾部通知：应原样返回，不前移
{
  const input = [S("S_top"), U("U1"), S("S_notice")];
  const out = c7n(input);
  check("2 unchanged identity", out === input);
  check("2 roles", out.map((m) => m.role).join(",") === "system,user,system", JSON.stringify(out.map((m) => m.role)));
}

// 3) 没有开头 system：应原样返回
{
  const input = [U("U1"), S("S_notice")];
  const out = c7n(input);
  check("3 unchanged identity", out === input);
  check("3 roles", out.map((m) => m.role).join(",") === "user,system", JSON.stringify(out.map((m) => m.role)));
}

// 4) 开头连续三条 system：应合并
{
  const input = [S("S1"), S("S2"), S("S3"), U("U1")];
  const out = c7n(input);
  check("4 merged", out[0].role === "system" && out[0].content === "S1\n\nS2\n\nS3", JSON.stringify(out[0].content));
  check("4 length", out.length === 2, String(out.length));
  check("4 user kept", out[1] === input[3]);
}

// 5) 边界：空数组 / 单个开头 system
{
  check("5 empty", c7n([]).length === 0);
  const one = [S("only")];
  check("5 single", c7n(one) === one);
}

console.log(failed === 0 ? "ALL_TESTS_PASSED" : `TESTS_FAILED=${failed}`);
process.exit(failed === 0 ? 0 : 1);
