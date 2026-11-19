// 最近调用分页的前端逻辑测试：直接从 router/page.py 里抠出真函数来跑，
// 不复制粘贴——复制的副本测过了，线上那份还能是错的。
// 跑法：node 测试_分页.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "router", "page.py"), "utf8");
// 源文件是 CRLF：不先归一化，下面按 "\n}\n" 找函数尾巴会一个都找不到
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

// 只取需要的几个函数连同它们依赖的小工具，避免整段页面脚本在 node 里报错
const picked = [];
for (const name of ["function esc(", "function logsAll", "function logPageState",
                    "function logWhen", "function pagerHtml"]) {
  const i = body.indexOf(name);
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  const j = body.indexOf("\n}\n", i) + 3;
  picked.push(body.slice(i, j));
}
const LOG_SIZES_M = body.match(/var LOG_SIZES=\[([^\]]*)\];/);
if (!LOG_SIZES_M) throw new Error("page.py 里找不到 LOG_SIZES");
const LOG_SIZES = LOG_SIZES_M[1].split(",").map(Number);
const S = { state: null, logPage: 1, logSize: 50 };

const run = new Function("S", picked.join("\n") +
  "\nreturn {logsAll, logPageState, logWhen, pagerHtml, esc};");
const f = run(S);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra ? "  " + extra : ""));
  if (!cond) failed++;
}
function mk(n) {
  return Array.from({ length: n }, (_, i) => ({
    time: "10:00:00", group: "g", ask: "q" + i, member: "m", result: "成功", ms: 5, ts: 0,
  }));
}

S.state = { logs: mk(0) };
let lp = f.logPageState();
check("空列表 1 页", lp.pages === 1 && lp.rows.length === 0);
check("空列表不出分页条", f.pagerHtml(lp) === "");

S.state = { logs: mk(120) }; S.logPage = 1; S.logSize = 50;
lp = f.logPageState();
check("120 条 / 每页 50 = 3 页", lp.pages === 3, "得到 " + lp.pages);
check("第 1 页 50 行", lp.rows.length === 50 && lp.rows[0].ask === "q0");
S.logPage = 3; lp = f.logPageState();
check("第 3 页 20 行", lp.rows.length === 20 && lp.rows[0].ask === "q100");
S.logPage = 9;
check("页码越界夹到最后一页", f.logPageState().page === 3);
S.logPage = 0;
check("页码小于 1 夹到第一页", f.logPageState().page === 1);

S.logSize = 0; S.logPage = 1; lp = f.logPageState();
check("选「全部」一页装完", lp.pages === 1 && lp.rows.length === 120 && f.pagerHtml(lp) === "");

S.logSize = 20; S.logPage = 2; lp = f.logPageState();
check("每页 20 第 2 页首行 q20", lp.rows[0].ask === "q20" && lp.pages === 6);
const h = f.pagerHtml(lp);
check("分页条显示「第 2 / 6 页」", h.includes("第 2 / 6 页"));
check("第 2 页「上一页」可点", h.includes('data-page="1"') && !h.includes('data-page="1" disabled'));
check("第 2 页「下一页」可点", h.includes('data-page="3"'));

S.logSize = 50; S.logPage = 1;
check("logWhen 没有 ts 时回落原字段", f.logWhen({ time: "10:11:12", ts: 0 }) === "10:11:12");
const now = Math.floor(Date.now() / 1000);
check("logWhen 今天的只显示时分秒", /^\d\d:\d\d:\d\d$/.test(f.logWhen({ time: "x", ts: now })));
const old = now - 3 * 86400;
check("logWhen 不是今天的带日期", /^\d+\/\d+ \d\d:\d\d$/.test(f.logWhen({ time: "x", ts: old })),
      f.logWhen({ time: "x", ts: old }));

console.log("\n失败 " + failed + " 项");
process.exitCode = failed ? 1 : 0;
