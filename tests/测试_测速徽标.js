// 成员测速格子与组并发徽标的渲染测试：直接从 router/page.py 里抠真函数跑。
// 钉两件事：
//   1. 成员行只出一个数（真实采样优先、手动兜底），坏数据不许再拼出
//      「undefined tok/s」/「整轮 NaN 秒」；
//   2. 组卡片头的并发徽标：合计、不限、跑满变黄、停用成员不计入。
// 跑法：node 测试_测速徽标.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

function pick(name) {
  const i = body.indexOf("function " + name + "(");
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  let depth = 0, started = false;
  for (let k = i; k < body.length; k++) {
    const ch = body[k];
    if (ch === "{") { depth++; started = true; }
    else if (ch === "}") {
      depth--;
      if (started && depth === 0) return body.slice(i, k + 1);
    }
  }
  throw new Error(name + " 没闭合");
}

const names = ["esc", "agoText", "speedOf", "genOf", "foldNote", "speedTitle",
               "spdHas", "spdClass", "spdText",
               "autoOf", "autoSpdClass", "autoSpdText", "autoSpdTitle",
               "spdPick", "spdShownClass", "spdShownText", "spdShownTitle", "spdHtml",
               "groupOf", "groupConcurInfo", "groupConcurHtml"];
const S = { state: { speed: {}, groups: [] } };
const f = new Function("S", names.map(pick).join("\n") +
  "\nreturn {" + names.join(",") + "};")(S);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}
function setSpeed(obj) { S.state.speed = obj; }
function setGroups(obj) { S.state.groups = obj; }
// 渲染出来的东西里出现这两个词，就说明又拼出了 NaN / undefined
function dirty(s) { return /NaN|undefined/.test(s); }

console.log("---- 折算说明：从折算值反推出字速度 ----");
check("conatus 样本反解 ≈1428", Math.abs(f.genOf(238.9, 697) - 1428) < 3, f.genOf(238.9, 697));
check("没首字时间 → 出字速度就是折算值", f.genOf(40.9) === 40.9, f.genOf(40.9));
check("首字就吃掉全部时间 → 反解不出（null）", f.genOf(40.9, 200 / 40.9 * 1000) === null);
check("坏 tps → null", f.genOf("abc", 100) === null);
check("折算文案带 200 token 口径",
      f.foldNote(238.9, 697).indexOf("按输出 200 token 折算") === 0, f.foldNote(238.9, 697));
check("折算文案写清首字和出字速度",
      f.foldNote(238.9, 697).indexOf("首字等 0.7 秒，之后每秒 1427 token") > 0,
      f.foldNote(238.9, 697));

console.log("---- 只有自动读数的成员：只出一格，显示采样值 ----");
setSpeed({ "m1": { auto: { tps: 60, n: 12, est: false, at: 1795118353, ttft: 800 } } });
let p = f.spdPick("m1");
check("spdPick 选自动", p && p.k === "auto", p && p.k);
check("文案就是一个数", f.spdShownText(p) === "60 tok/s", f.spdShownText(p));
check("来源靠样式区分（.spd.auto）", f.spdShownClass(p) === "spd auto fast", f.spdShownClass(p));
let html = f.spdHtml("m1");
check("spdHtml 只渲染一格", (html.match(/data-spd=/g) || []).length === 1, html);
check("spdHtml 里没有旧的自动那格", html.indexOf("data-autospd") < 0, html);
check("数字旁不写「自动」", html.indexOf("自动") < 0, html);
let t = f.spdShownTitle(p);
check("悬停写清来源「这是真实请求采的（最近 12 次，平均）」",
      t.indexOf("这是真实请求采的（最近 12 次，平均）") === 0, t.split("\n")[0]);
check("悬停带折算说明", t.indexOf("按输出 200 token 折算") > 0);
check("自动悬停没有 NaN / undefined", !dirty(t), t);

console.log("---- 采样读数标旧时，悬停要说清是旧账 ----");
p = f.spdPick("m1");
setSpeed({ "m1": { auto: { tps: 60, n: 5, at: 1795118353, stale: true } } });
t = f.spdShownTitle(f.spdPick("m1"));
check("stale 悬停有「快照旧账」", t.indexOf("快照旧账") >= 0, t.split("\n")[0]);

console.log("---- 正常手动读数 ----");
const GOOD = { tps: 40.9, ms: 1442, tok: 59, est: false, at: 1795118353, mode: "流式", ttft: 989 };
setSpeed({ "m2": GOOD });
check("spdHas 认它", f.spdHas(GOOD) === true);
check("徽标写 40.9 tok/s", f.spdText(GOOD) === "40.9 tok/s", f.spdText(GOOD));
check("档位 fast（≥40）", f.spdClass(GOOD) === "spd fast", f.spdClass(GOOD));
t = f.speedTitle(GOOD);
check("悬停写清来源「这是手动测速测的」", t.indexOf("这是手动测速测的") === 0, t.split("\n")[0]);
check("悬停写清折算：首字 1.0 秒 / 之后每秒 51 token",
      t.indexOf("按输出 200 token 折算：首字等 1.0 秒，之后每秒 51 token") > 0, t);
check("标题保留整轮 1.4 秒 / 59 个 token",
      t.indexOf("整轮 1.4 秒吐出 59 个 token") >= 0);
check("标题没有 NaN / undefined", !dirty(t));
html = f.spdHtml("m2");
check("spdHtml 渲染手动那格", html.indexOf("data-spd=") >= 0 && html.indexOf("40.9 tok/s") >= 0, html);
check("手动也只有一格", (html.match(/data-spd=/g) || []).length === 1, html);

console.log("---- 采样优先，但旧采样不许压住刚测的手动读数 ----");
const MAN_OLD = { tps: 40.9, ms: 1442, tok: 59, at: 100 };
const MAN_NEW = { tps: 40.9, ms: 1442, tok: 59, at: 300 };
const AUTO_NEW = { auto: { tps: 238.9, n: 12, at: 200, ttft: 697 } };
const AUTO_STALE = { auto: { tps: 238.9, n: 12, at: 200, ttft: 697, stale: true } };
setSpeed({ "m3": Object.assign({}, MAN_OLD, AUTO_NEW) });
p = f.spdPick("m3");
check("有新鲜采样：显示采样（哪怕手动更早）", p.k === "auto" && f.spdShownText(p) === "238.9 tok/s",
      f.spdShownText(p));
setSpeed({ "m3": Object.assign({}, MAN_OLD, AUTO_STALE) });
p = f.spdPick("m3");
check("采样是旧账、手动更早：仍显示采样", p.k === "auto", p.k);
setSpeed({ "m3": Object.assign({}, MAN_NEW, AUTO_STALE) });
p = f.spdPick("m3");
check("采样是旧账、手动更新：显示手动", p.k === "manual" && f.spdShownText(p) === "40.9 tok/s",
      p.k + " " + f.spdShownText(p));
check("手动那格样式还在", f.spdShownClass(p) === "spd fast", f.spdShownClass(p));

console.log("---- 手改坏/半截记录：有 tps 缺 ms ----");
const HALF = { tps: 50, tok: 40 };
setSpeed({ "m4": HALF });
check("spdHas 仍认（tps 在）", f.spdHas(HALF) === true);
t = f.speedTitle(HALF);
check("标题不拼「整轮 NaN 秒」", !dirty(t) && t.indexOf("读数不完整") >= 0, t.split("\n")[0]);
check("半截记录也不写来源那行", t.indexOf("上游自己报的 usage") < 0, t);

console.log("---- 失败 / 样本太小 / 空对象 ----");
check("失败记录：徽标写测速失败", f.spdText({ err: "HTTP 429" }) === "测速失败");
check("失败记录：红色档", f.spdClass({ err: "HTTP 429" }) === "spd bad");
check("样本太小：不显示数字", f.spdText({ tps: 11000, weak: true }) === "样本太小");
check("样本太小：weak 档", f.spdClass({ tps: 11000, weak: true }) === "spd weak");
check("空对象：什么都没有", f.spdText({}) === "" && f.spdClass({}) === "spd none");
check("没有这个成员的读数：empty", f.spdText(null) === "" && f.spdClass(null) === "spd none");

console.log("---- 坏数据：tps 不是正数就别显示（undefined tok/s 的老坑） ----");
setSpeed({ "m5": { tps: null, ms: 1000, tok: 40 },
           "m6": { tps: "50", ms: 1000, tok: 40 },
           "m7": { auto: { tps: "60", n: 12, at: 1 } },
           "m8": { tps: -3, ms: 1000, tok: 40 } });
["m5", "m6", "m7", "m8"].forEach(function (m) {
  const pp = f.spdPick(m), h = f.spdHtml(m);
  check(m + "：没有可用读数就不选", pp === null, JSON.stringify(pp));
  check(m + "：格子留空、不给数字", h.indexOf("tok/s") < 0 && !dirty(h), h);
});
setSpeed({});
html = f.spdHtml("nobody");
check("查不到的成员：空格子", html.indexOf("tok/s") < 0 && !dirty(html), html);

console.log("---- 档位分界 ----");
check("3.5 → slow", f.spdClass({ tps: 3.5, ms: 1000, tok: 40 }) === "spd slow");
check("20 → 中档（不着色）", f.spdClass({ tps: 20, ms: 1000, tok: 40 }) === "spd ", f.spdClass({ tps: 20 }));
check("150 → fast", f.spdClass({ tps: 150, ms: 1000, tok: 40 }) === "spd fast");

console.log("---- 组卡头的并发徽标 ----");
const GRPS = [
  { name: "g1", members: [
      { display: "a", concur: { cap: 8, inflight: 8 } },
      { display: "b", concur: { cap: 8, inflight: 8 } },
      { display: "c", concur: { cap: 0, inflight: 2 } }],
    concur: { cap: 16, unlimited: true, inflight: 18 } },
  { name: "g2", members: [
      { display: "a", concur: { cap: 8, inflight: 8 } },
      { display: "b", concur: { cap: 8, inflight: 8 } }],
    concur: { cap: 16, unlimited: false, inflight: 16 } },
  { name: "g3", members: [
      { display: "a", disabled: true, concur: { cap: 8, inflight: 0 } }],
    concur: { cap: 0, unlimited: false, inflight: 0 } },
  { name: "g4", members: [], concur: { cap: 0, unlimited: false, inflight: 0 } }
];
setGroups(GRPS);
let gi = f.groupConcurInfo("g1");
check("有成员不限：写「并发 18/不限」", gi.text === "并发 18/不限", gi.text);
check("有不限成员：谈不上跑满，不着色", gi.cls === "tag plain", gi.cls);
check("悬停逐成员列 inf/cap（不限写「不限」）",
      gi.title.indexOf("a 8/8") >= 0 && gi.title.indexOf("c 2/不限") >= 0, gi.title);
check("悬停末句「这是各成员上限的合计，不是组级限流」",
      gi.title.split("\n").pop() === "这是各成员上限的合计，不是组级限流", gi.title.split("\n").pop());
gi = f.groupConcurInfo("g2");
check("全部有上限：写「并发 16/16」", gi.text === "并发 16/16", gi.text);
check("每个成员都跑满：warn", gi.cls === "tag warn", gi.cls);
setGroups([{ name: "g2b", members: [
      { display: "a", concur: { cap: 8, inflight: 8 } },
      { display: "b", concur: { cap: 8, inflight: 3 } }],
    concur: { cap: 16, unlimited: false, inflight: 11 } }]);
check("有一个没跑满就不着色", f.groupConcurInfo("g2b").cls === "tag plain");
setGroups(GRPS);              // 上面临时换过整张表，这里换回来
gi = f.groupConcurInfo("g3");
check("停用成员不计入合计：0/0", gi.text === "并发 0/0", gi.text);
check("停用成员不进悬停明细", gi.title.indexOf("a 8/8") < 0, gi.title);
gi = f.groupConcurInfo("g4");
check("空组：0/0、不着色", gi.text === "并发 0/0" && gi.cls === "tag plain", gi.text);
gi = f.groupConcurInfo("没这个组");
check("查不到的组：0/0，不炸", gi.text === "并发 0/0", gi.text);
html = f.groupConcurHtml("g1");
check("组徽标带 data-gconcur 供轮询刷新", html.indexOf('data-gconcur="g1"') >= 0, html);
check("组徽标没有 NaN / undefined", !dirty(html), html);

console.log(failed ? "\n" + failed + " 项失败" : "\n全部通过");
process.exit(failed ? 1 : 0);