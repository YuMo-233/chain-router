// 最近调用分页的前端逻辑测试：直接从 router/page.py 里抠出真函数来跑，
// 不复制粘贴——复制的副本测过了，线上那份还能是错的。
// 跑法：node 测试_分页.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
// 源文件是 CRLF：不先归一化，下面按 "\n}\n" 找函数尾巴会一个都找不到
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

// 只取需要的几个函数连同它们依赖的小工具，避免整段页面脚本在 node 里报错
const picked = [];
for (const name of ["function esc(", "function logsAll", "function logPageState",
                    "function logWhen", "function pagerHtml", "function logKey",
                    "function attemptsRow", "function logMeta", "function fmtMs",
                    // attemptsRow 用 dispName 把成员 pid 串翻成显示名，它又依赖 pidNames
                    "function pidNames", "function dispName"]) {
  const i = body.indexOf(name);
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  const j = body.indexOf("\n}\n", i) + 3;
  picked.push(body.slice(i, j));
}
// attemptsRow 里要用到中文类别表，一起抠出来
const KIND_M = body.match(/var KIND_CN=\{[\s\S]*?\};/);
if (!KIND_M) throw new Error("page.py 里找不到 KIND_CN");
picked.push(KIND_M[0]);
const LOG_SIZES_M = body.match(/var LOG_SIZES=\[([^\]]*)\];/);
if (!LOG_SIZES_M) throw new Error("page.py 里找不到 LOG_SIZES");
const LOG_SIZES = LOG_SIZES_M[1].split(",").map(Number);
const S = { state: null, logPage: 1, logSize: 50 };

const run = new Function("S", picked.join("\n") +
  "\nreturn {logsAll, logPageState, logWhen, pagerHtml, esc, logKey, attemptsRow, logMeta, fmtMs};");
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

// ---- 展开明细 attemptsRow ----
const row1 = {
  ts: 100, time: "10:00:00", group: "g", member: "prov/model-b", result: "成功", ms: 1200,
  ok: true,
  attempts: [
    { member: "prov/model-c", ok: false, kind: "quota", why: "频率超限", ms: 900 },
    { member: "prov/model-d", ok: false, skip: true, kind: "", why: "冷却中，还要 40 秒", ms: 0 },
    { member: "prov/model-b", ok: true, kind: "", why: "", ms: 1200 },
  ],
};
const h1 = f.attemptsRow(row1);
check("明细按顺序排出三行", (h1.match(/class="att"/g) || []).length === 3);
check("失败那行标「失败」", h1.includes(">失败<"));
check("跳过的不算失败", h1.includes(">跳过<") && (h1.match(/>失败</g) || []).length === 1);
check("成功那行标「成功」", h1.includes(">成功<"));
check("失败原因带中文类别", h1.includes("额度用尽：频率超限"));
check("冷却跳过写清原因", h1.includes("冷却中，还要 40 秒"));
check("有耗时的显示耗时", h1.includes("1200ms") && h1.includes("900ms"));
check("表头写清试了几个", h1.includes("这次请求内部试了 3 个"));
// 列数跟着表头走：时间/组/问的什么/模型/结果/耗时 + 输入/输出/合计 = 9
check("明细横跨整行（列数加了缓存列与原始回复列，10→11）", h1.includes('colspan="11"'));

const h2 = f.attemptsRow({ time: "x", ts: 1, attempts: [] });
check("旧记录没明细时给一句人话", h2.includes("旧记录"));

const longWhy = "HTTP 504 " + "x".repeat(200);
const h3 = f.attemptsRow({ time:"t", ts:2, attempts:[
  {member:"prov/a", ok:false, kind:"transient", why:longWhy, ms:5}]});
check("超长错误页在屏幕上截短", (function(){
  // title 属性里本来就存着全文，所以要取 <span class="attw" ...> 和 </span> 之间那段可见文字
  const m = h3.match(/<span class="attw"[^>]*>([\s\S]*?)<\/span>/);
  return !!m && m[1].includes("…") && !m[1].includes("x".repeat(200));
})());
check("截短后原文仍在 title 里", h3.includes("x".repeat(200)));

// 折叠键：同一条记录两次算同一个键（轮询重绘不丢展开），换一条就不同
const k1 = f.logKey(row1), k1b = f.logKey(Object.assign({}, row1));
const k2 = f.logKey(Object.assign({}, row1, { ms: 1300 }));
check("同一条记录键相同", k1 === k1b);
check("不同记录键不同", k1 !== k2);

// ---- logMeta：转了几次 / 跳过几个 / 能不能点开 ----
const mA = f.logMeta(row1);
check("转过 1 次、跳过 1 个分开算", mA.turns === 1 && mA.skips === 1, JSON.stringify(mA));
check("徽标写「转了 1 次 · 跳过 1 个」", mA.badge === "转了 1 次 · 跳过 1 个", mA.badge);
check("转过人的行能点开", mA.canopen === true);

// 真实踩到的反例：3 条明细里 2 条是冷却跳过，只真打了 1 个而且成功
const allSkip = { ts: 9, time: "02:37:29", member: "prov/model-b", ok: true, result: "成功",
  attempts: [
    { member: "prov/model-e/x", ok: false, skip: true, why: "冷却中，还要 57 秒", ms: 0 },
    { member: "prov/model-c/y", ok: false, skip: true, why: "冷却中，还要 13 秒", ms: 0 },
    { member: "prov/model-b", ok: true, ms: 2750 }] };
const mB = f.logMeta(allSkip);
check("跳过不算「转了」", mB.turns === 0 && mB.skips === 2, JSON.stringify(mB));
check("只有跳过时徽标只写跳过", mB.badge === "跳过 2 个", mB.badge);
check("只有跳过时也能点开（不然不知道为啥直接跳到 model-b）", mB.canopen === true);

// 一次过、没换人、没跳过：点开只有一条没信息，不该能点
const mC = f.logMeta({ attempts: [{ member: "prov/model-b", ok: true, ms: 800 }] });
check("一次过的不带徽标", mC.badge === "", mC.badge);
check("一次过的不能点开", mC.canopen === false);
check("一次就失败的行能点开",
      f.logMeta({ attempts: [{ member: "a", ok: false, why: "x", ms: 1 }] }).canopen === true);
check("没明细的老记录不能点开", f.logMeta({}).canopen === false);

console.log("\n失败 " + failed + " 项");
process.exitCode = failed ? 1 : 0;
