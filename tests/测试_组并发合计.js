// 组卡片「总并发上限」徽标的前端口径回归测试：直接从 router/page.py 里抠出真函数来跑，
// 不复制粘贴——复制的副本测过了，线上那份还能是错的。
// 钉住郁酱那条口径：冷却/暂让（left>0）的成员不计入合计，只降权排队尾（left==0）的计入。
// 跑法：node 测试_组并发合计.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
// 源文件是 CRLF，先归一化，否则按行找函数尾巴会一个都找不到
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

// 按大括号配对抠函数体
function extract(name) {
  const i = body.indexOf(name);
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  let k = body.indexOf("{", i), depth = 0;
  for (; k < body.length; k++) {
    const ch = body[k];
    if (ch === "{") depth++;
    else if (ch === "}") { depth--; if (depth === 0) break; }
  }
  return body.slice(i, k + 1);
}
const picked = ["function groupOf(", "function groupConcurInfo("].map(extract);

const S = { state: null };
const run = new Function("S", picked.join("\n") +
  "\nreturn {groupOf, groupConcurInfo};");
const f = run(S);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra ? "  " + extra : ""));
  if (!cond) failed++;
}

function group(members) {
  return { name: "g", concur: { cap: 10, unlimited: false, inflight: 1 }, members: members };
}
function m(id, left, concur, extra) {
  const x = { id: id, display: id, disabled: false, left: left, concur: concur };
  if (extra) Object.assign(x, extra);
  return x;
}

// ---- 排除冷却/暂让（left>0），降权排队尾（left==0）计入 ----
S.state = { groups: [group([
  m("a", 0, { cap: 8, inflight: 1 }),
  m("b", 120, { cap: 8, inflight: 0 }),               // 红色冷却
  m("c", 5, { cap: 4, inflight: 0 }, { avoid: true }), // 黄色暂让/避让
  m("d", 0, { cap: 2, inflight: 0 }, { demote: 60 }),  // 只排队尾，能接请求
])] };
let info = f.groupConcurInfo("g");
check("徽标文本仍是「并发 1/10」", info.text === "并发 1/10", info.text);
check("提示写明已排除冷却/暂让成员", /已排除冷却\/暂让成员 2 个/.test(info.title), info.title);
check("提示列出被排除的成员名", /b（冷却 120 秒）/.test(info.title) && /c（冷却 5 秒）/.test(info.title), info.title);
check("被排除的成员不进提示的明细行", !/^b 0\//m.test(info.title), info.title);
check("降权排队尾的成员仍在明细里", /d 0\/2/.test(info.title), info.title);

// ---- 全组都在冷却：不显示跑满黄灯，提示点明 ----
S.state = { groups: [group([
  m("a", 9, { cap: 8, inflight: 8 }),
  m("b", 1, { cap: 2, inflight: 2 }),
])] };
info = f.groupConcurInfo("g");
check("全组冷却 → 不判跑满（白底，不黄）", info.cls === "tag plain", info.cls);
check("全组冷却 → 提示点明已排除 2 个", /已排除冷却\/暂让成员 2 个/.test(info.title), info.title);

// ---- 没冷却成员时行为跟以前一致（跑满判法不变） ----
S.state = { groups: [group([
  m("a", 0, { cap: 8, inflight: 8 }),
  m("b", 0, { cap: 2, inflight: 2 }),
])] };
info = f.groupConcurInfo("g");
check("两个都跑满 → 变黄", info.cls === "tag warn", info.cls);
check("没冷却成员时提示不出现排除说明", !/已排除冷却/.test(info.title), info.title);

// ---- 停用的照旧排除，冷却照旧排除 ----
S.state = { groups: [group([
  m("a", 0, { cap: 8, inflight: 1 }),
  Object.assign(m("b", 0, { cap: 8, inflight: 0 }), { disabled: true }),
  m("c", 4, { cap: 8, inflight: 0 }),
])] };
info = f.groupConcurInfo("g");
check("停用与冷却都不进明细", !/b 0\//.test(info.title) && !/c 0\//.test(info.title), info.title);
check("只剩 a 时提示只列 a", /^a 1\/8/m.test(info.title), info.title);

console.log(failed ? ("FAILED " + failed + " 项") : "全部通过");
process.exit(failed ? 1 : 0);
