// 组卡片（Item 457 v3）前端逻辑测试：直接从 router/page.py 里抠出真函数来跑，
// 不复制粘贴——复制的副本测过了，线上那份还能是错的。
// 跑法：node 测试_组卡片.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
// 源文件是 CRLF，先归一化，否则按行找函数尾巴会一个都找不到
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

// 按大括号配对抠函数体：有的一行就写完了（tmRequestOf 这种），不能靠找 "\n}\n"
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
const names = ["function esc(", "function exposeOf(", "function exposePillHtml(",
               "function groupHealthHtml(", "function groupSummaryHtml(",
               "function diffCount(", "function dirtyCount(",
               "function subPickList(", "function tmRequestOf(",
               "function cdMemberOf(", "function rtMemberOf(", "function memdetHtml(",
               "function rlogLv(", "function rlogMatch("];
const picked = names.map(extract);

const S = { cfg: null, state: null, memdet: {}, baseCfg: null, logQ: "", logLv: "", logFail: false };

// 这三个依赖运行时的状态/速度表，测试里给确定性替身
const offOf = function (g) { return (S.off && S.off[g]) || []; };
const reachGroups = function (x) {
  const seen = {};
  (function go(n) {
    ((S.cfg.chains[n]) || []).forEach(function (m) {
      if (m.charAt(0) === "@") { const t = m.slice(1); if (!seen[t]) { seen[t] = 1; go(t); } }
    });
  })(x);
  return seen;
};
const speedOf = function (d) { return (S.speed && S.speed[d]) || null; };
const spdHas = function (p) { return !!(p && p.tps > 0); };
const spdShownText = function (p) { return p ? Math.round(p.tps) + " tok/s" : "—"; };

const run = new Function("S", "offOf", "reachGroups", "speedOf", "spdHas", "spdShownText",
  picked.join("\n") +
  "\nreturn {exposeOf, exposePillHtml, groupHealthHtml, groupSummaryHtml, diffCount, dirtyCount," +
  " subPickList, tmRequestOf, cdMemberOf, rtMemberOf, memdetHtml, rlogLv, rlogMatch, esc};");
const f = run(S, offOf, reachGroups, speedOf, spdHas, spdShownText);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra ? "  " + extra : ""));
  if (!cond) failed++;
}

// ---------------- 暴露开关 ----------------
S.cfg = { system_inject_by_chain: { a: { on: true, text: "x" }, b: { expose: false }, c: "乱写" } };
check("缺 expose 键 → 暴露", f.exposeOf("a") === true);
check("expose: false → 不暴露", f.exposeOf("b") === false);
check("整份配置里没有这个组 → 暴露", f.exposeOf("zz") === true);
check("组记录不是对象 → 按暴露算，不崩", f.exposeOf("c") === true);
S.cfg = {};
check("没有 system_inject_by_chain 也不崩", f.exposeOf("a") === true);

S.cfg = { system_inject_by_chain: { a: { expose: true }, b: { expose: false } } };
check("胶囊：暴露写下游可见", /下游可见/.test(f.exposePillHtml("a")) && !/ expstat off/.test(f.exposePillHtml("a")));
check("胶囊：关掉写下游看不见且带 off 样式", /下游看不见/.test(f.exposePillHtml("b")) && /expstat off/.test(f.exposePillHtml("b")));
check("胶囊带 data-expstat 锚点（局部刷新靠它）", /data-expstat/.test(f.exposePillHtml("a")));

// ---------------- 组头健康 ----------------
S.state = null;
check("没有轮询数据时不画健康标签", f.groupHealthHtml("g") === "");
S.state = { groups: [{ name: "g", members: [
  { id: "pa/1", display: "pa/1", disabled: false, left: 0, ok_at: 1 },
  { id: "pa/2", display: "pa/2", disabled: false, left: 120, ok_at: 0 },
  { id: "pa/3", display: "pa/3", disabled: true, left: 0, ok_at: 0 } ] }] };
S.off = { g: ["pa/3"] };
const gh = f.groupHealthHtml("g");
check("健康：1 正常", /1 正常/.test(gh), gh);
check("健康：1 冷却", /1 冷却/.test(gh));
check("健康：1 停用", /1 停用/.test(gh));
check("健康：组名对不上就空", f.groupHealthHtml("nope") === "");

// ---------------- 摘要条 ----------------
S.cfg = { chains: { g: ["pa/1", "pa/2"] }, system_inject_by_chain: { g: { expose: false } } };
S.speed = { "pa/1": { tps: 42.4 }, "pa/2": { tps: 12 } };
// 摘要要数「展开后的真实成员」：三个都在，停用那条靠 S.off 计
S.state = { groups: [{ name: "g", members: [
  { id: "pa/1", display: "pa/1", disabled: false, left: 0, ok_at: 1 },
  { id: "pa/2", display: "pa/2", disabled: false, left: 0, ok_at: 1 },
  { id: "pa/3", display: "pa/3", disabled: false, left: 0, ok_at: 1 } ] }] };
const sum = f.groupSummaryHtml("g");
check("摘要：真实成员数（子组展开后比占位多）", /<b>3<span/.test(sum), sum.slice(0, 200));
check("摘要：标出占几格", /\/ 占 2 格/.test(sum));
check("摘要：停用数", /<b>1<\/b><span>停用<\/span>/.test(sum));
check("摘要：最快速度取快的那个", /42 tok\/s/.test(sum) && !/12 tok\/s/.test(sum));
check("摘要：暴露状态", /不可见/.test(sum));

// ---------------- 未保存改动计数 ----------------
check("逐叶子数：改一个标量算 1 处", f.diffCount({ a: 1, b: 2 }, { a: 9, b: 2 }) === 1);
check("逐叶子数：嵌套里改两个算 2 处",
  f.diffCount({ a: { x: 1, y: 2 } }, { a: { x: 3, y: 4 } }) === 2);
check("逐叶子数：数组整体比，改动算 1 处", f.diffCount({ a: [1, 2] }, { a: [2, 1] }) === 1);
check("逐叶子数：多一个键也算 1 处", f.diffCount({ a: 1 }, { a: 1, b: 2 }) === 1);
check("逐叶子数：一模一样是 0", f.diffCount({ a: [1, { b: 2 }] }, { a: [1, { b: 2 }] }) === 0);
S.cfg = { a: 1 }; S.baseCfg = { a: 2 };
check("dirtyCount 拿基线比", f.dirtyCount() === 1);
S.baseCfg = null;
check("还没拿到基线时不算脏", f.dirtyCount() === 0);

// ---------------- 加入子组的候选 ----------------
S.cfg = { chains: { g: ["@a", "pa/1"], a: ["pa/1"], b: ["pa/2"], c: ["@g"] } };
const lst = f.subPickList("g");
function cand(name) { return lst.filter(function (x) { return x.name === name; })[0]; }
check("候选：本组自己不能选", cand("g").ok === false && /本组自己/.test(cand("g").reason));
check("候选：已经引用的不能选", cand("a").ok === false && /已经引用/.test(cand("a").reason));
check("候选：会成环的不能选", cand("c").ok === false && /成环/.test(cand("c").reason));
check("候选：能加的标出来", cand("b").ok === true && /1 个成员 · 可加/.test(cand("b").meta), cand("b").meta);
check("候选：列出所有组（含不能选的）", lst.length === 4);

// ---------------- 成员行「这格设置」 ----------------
S.cfg = { timeout_by_member: { "pa/1": { request: 300 } }, cooldown_by_member: { "pa/1": 600, "pa/2": { base: 5 } }, retry_by_member: { "pa/1": 3 }, request_timeout: 360, inline_retry: 2 };
check("超时值取到 300", f.tmRequestOf("pa/1") === 300);
check("超时没配是空串（显示 placeholder）", f.tmRequestOf("pa/9") === "");
check("冷却值取到 600", f.cdMemberOf("pa/1") === 600);
check("冷却存成对象（旧格式）不当作固定值", f.cdMemberOf("pa/2") === "");
check("重试值取到 3", f.rtMemberOf("pa/1") === 3);
check("重试 0 是有效值，不是空", f.rtMemberOf("pa/0") === "");

S.memdet = {};
const mh1 = f.memdetHtml("g", "pa/1");
check("收起时只给一个展开按钮", /展开这格设置/.test(mh1) && !/data-memdet=/.test(mh1));
S.memdet = { "g|pa/1": true };
const mh2 = f.memdetHtml("g", "pa/1");
check("展开后三格都在", /data-memdet="request"/.test(mh2) && /data-memdet="cooldown"/.test(mh2) && /data-memdet="retry"/.test(mh2));
check("展开后填上现值", /value="300"/.test(mh2) && /value="600"/.test(mh2) && /value="3"/.test(mh2));
check("填过的格子给「恢复全局」", /恢复全局/.test(mh2));
// pa/2 的冷却是旧格式（对象），取值算空 → 那格没有「恢复全局」
S.memdet = { "g|pa/2": true };
const mh3 = f.memdetHtml("g", "pa/2");
check("没填的格子不给恢复按钮", !/data-field="cooldown"/.test(mh3) && /data-memdet="cooldown"/.test(mh3));

// ---------------- 日志过滤 ----------------
check("ERROR 行认成报错", f.rlogLv({ m: "[up] ERROR boom" }) === "err");
check("中文报错行也认成报错", f.rlogLv({ m: "请求失败：上游超时" }) === "err");
check("WARNING 行认成警告", f.rlogLv({ m: "WARNING 冷却中" }) === "warn");
check("普通行没有级别", f.rlogLv({ m: "started on :8080" }) === "");
check("raw 行（没 m）不崩", f.rlogLv({ k: "raw" }) === "");
const rows = [{ m: "started" }, { m: "WARNING 冷却中" }, { m: "ERROR boom" }];
const pick = function (q, lv, fail) { return rows.filter(function (r) { return f.rlogMatch(r, q, lv, fail); }).length; };
check("不加过滤全显示", pick("", "", false) === 3);
check("关键字不分大小写", pick("WARN", "", false) === 1);
check("级别 warn 只留警告（报错不算）", pick("", "warn", false) === 1);
check("级别 err 只留报错", pick("", "err", false) === 1);
check("只看失败等价于 err", pick("", "", true) === 1);
check("关键字 + 级别叠加", pick("boom", "err", false) === 1 && pick("started", "err", false) === 0);

console.log(failed ? ("FAILED " + failed + " 项") : "全部通过");
process.exit(failed ? 1 : 0);
