// 调用历史弹层（成员历史 / 会话历史）的渲染测试：直接从 router/page.py 里抠真函数跑。
// 钉两件事：
//   1. 行与计数只由 mhistTbodyHtml / mhistCountText 这几个纯函数生成，
//      重建弹层与轮询只换数据（mhistRefresh）共用同一套行，两条路径画出来逐行一致；
//   2. 分页条只在页数/页码变了才重画，单页不出按钮，多页四颗按钮齐全。
// 跑法：node 测试_历史面板.js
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
// KIND_CN 是 var 字面量不是函数，单独按定义抠，别手抄（抄了会跟真源码漂移）
function pickVar(name) {
  const m = body.match(new RegExp("var " + name + "=\\{[\\s\\S]*?\\};"));
  if (!m) throw new Error("page.py 里找不到 var " + name);
  return m[0];
}

// 核心函数 + 它们各自用到的依赖，一起抠进同一个作用域
const names = ["esc", "rawBtnHtml", "mhistKey", "sessCell", "logWhen", "logMeta", "mhistRowHtml",
               "mhistTbodyHtml", "mhistCountText", "mhistScrollTopOf", "mhistPager",
               "fmtTok", "tokOf", "tokMissWhy", "tokCacheWhy", "tokCell", "attemptsRow",
               "pidNames", "dispName", "fmtMs"];
const S = { mhist: null, meta: { config: { pid_names: { v1: "显示名" } } } };
const f = new Function("S", "KIND_CN",
  names.map(pick).join("\n") + "\n" + pickVar("KIND_CN") +
  "\nreturn {" + names.join(",") + "};")(S, {});

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}
// 渲染出来的东西里出现这两个词，就说明又拼出了 NaN / undefined
function dirty(s) { return /NaN|undefined/.test(String(s)); }
function mkRow(o) {
  return Object.assign({
    id: "R1", ts: 0, time: "10:00:00", member: "v1/m1", group: "g", sess: "s1",
    semoji: "🐶", result: "成功", ms: 820, ok: true,
    attempts: [{ ok: true }], tin: 1200, tout: 340, ttot: 1540, tcache: 200
  }, o);
}
function mkState(kind) {
  return { kind: kind || "member", key: "v1/m1", title: "显示名", page: 1, size: 50,
           total: 0, rows: [], open: {} };
}
function mkMask(scrollTop) {
  // 桩弹层：querySelector 按选择器串给结果，模拟「.db, .tw」这个分组选择器
  return { querySelector: function (sel) {
    return sel === ".db, .tw" ? { scrollTop: scrollTop } : null;
  } };
}
function trCount(html) {
  return (String(html).match(/<tr[ >]/g) || []).length;
}

console.log("---- 行数：N 条行出 N 行，空数组出空串 ----");
const s3 = mkState(); s3.rows = [mkRow({ id: "R1" }), mkRow({ id: "R2" }), mkRow({ id: "R3" })];
check("3 条行 → 3 个 <tr>", trCount(f.mhistTbodyHtml(s3)) === 3, trCount(f.mhistTbodyHtml(s3)));
check("空数组 → 空串", f.mhistTbodyHtml(mkState()) === "", f.mhistTbodyHtml(mkState()));
check("行里不出现 NaN / undefined", !dirty(f.mhistTbodyHtml(s3)));
check("行渲染不缺时间/组/结果", f.mhistTbodyHtml(s3).indexOf("10:00:00") > 0 &&
      f.mhistTbodyHtml(s3).indexOf("成功") > 0);

console.log("---- 行渲染分成员模式 / 会话模式两种列 ----");
S.mhist = mkState("member"); S.mhist.rows = [mkRow()];
const memHtml = f.mhistTbodyHtml(S.mhist);
check("成员模式：第三列是会话格（带 session-history 钩子）",
      memHtml.indexOf('data-act="session-history"') > 0, memHtml.indexOf('data-act="session-history"'));
check("成员模式：不走会话模式的模型列", memHtml.indexOf("<td class=\"mono\">") < 0);
S.mhist = mkState("sess"); S.mhist.rows = [mkRow()];
const sessHtml = f.mhistTbodyHtml(S.mhist);
check("会话模式：第三列是模型名（mono 单元格）",
      sessHtml.indexOf('<td class="mono">v1/m1</td>') > 0, sessHtml.indexOf('<td class="mono">'));
check("会话模式：不出现会话格钩子", sessHtml.indexOf("session-history") < 0);
check("两种模式都带时间与耗时格子", memHtml.indexOf("820ms") > 0 && sessHtml.indexOf("820ms") > 0);
// 能点开的内部明细：一次失败也算「有东西看」，行上要挂展开钩子
check("换过人的行带 mhist-open 钩子",
      f.mhistTbodyHtml({ kind: "member", rows: [mkRow({ attempts: [{ ok: false }, { ok: true }] })], open: {} })
        .indexOf('data-act="mhist-open"') > 0);

console.log("---- 计数文案：有进行中 / 没进行中 ----");
check("有进行中：共 N 条 · M 条进行中",
      f.mhistCountText({ total: 42 }, [{ id: "a" }, { id: "b" }]) ===
        "共 42 条 · <b style=\"color:#b45309\">2 条进行中</b>",
      f.mhistCountText({ total: 42 }, [{ id: "a" }, { id: "b" }]));
check("没进行中：只有共 N 条，不写「0 条进行中」",
      f.mhistCountText({ total: 42 }, []) === "共 42 条",
      f.mhistCountText({ total: 42 }, []));
check("没进行中时不传列表也不出错", f.mhistCountText({ total: 0 }, null) === "共 0 条");
check("计数文案不出现 NaN / undefined", !dirty(f.mhistCountText({ total: 7 }, [])));

console.log("---- 滚动位置：没有滚动容器给 0，有就照读 ----");
check("弹层里没有滚动容器 → 0", f.mhistScrollTopOf({ querySelector: function () { return null; } }) === 0);
check("弹层里没有 querySelector → 0", f.mhistScrollTopOf(null) === 0);
check("滚动容器 scrollTop=350 → 350", f.mhistScrollTopOf(mkMask(350)) === 350,
      f.mhistScrollTopOf(mkMask(350)));
check("滚动容器 scrollTop 没设 → 0", f.mhistScrollTopOf(mkMask(undefined)) === 0);

console.log("---- 重建与刷新共用同一套行（本单核心）----");
S.mhist = mkState("member"); S.mhist.rows = s3.rows;
const expect = S.mhist.rows.map(function (x, ri) { return f.mhistRowHtml(x, ri, false); }).join("");
check("mhistTbodyHtml 等于逐条过 mhistRowHtml 拼起来（成员模式）",
      f.mhistTbodyHtml(S.mhist) === expect);
S.mhist = mkState("sess"); S.mhist.rows = s3.rows;
const expect2 = S.mhist.rows.map(function (x, ri) { return f.mhistRowHtml(x, ri, true); }).join("");
check("mhistTbodyHtml 等于逐条过 mhistRowHtml 拼起来（会话模式）",
      f.mhistTbodyHtml(S.mhist) === expect2);
// 源码级再钉一次：重建弹层与刷新数据都必须走 mhistTbodyHtml，不许各画各的
const srcOk = /function renderMhist[\s\S]*?mhistTbodyHtml[\s\S]*?\}/.test(body) &&
              /function mhistRefresh[\s\S]*?mhistTbodyHtml[\s\S]*?\}/.test(body);
check("renderMhist 与 mhistRefresh 都调用 mhistTbodyHtml", srcOk);
check("刷新不拆外壳：mhistRefresh 只换行与计数，不碰 innerHTML 整壳",
      /function mhistRefresh[\s\S]*?tb\.innerHTML=mhistTbodyHtml\(s\);[\s\S]*?\}/.test(body));

console.log("---- 分页条：单页空、多页四颗按钮 ----");
check("只有 1 页 → 空串", f.mhistPager(1, 1) === "", f.mhistPager(1, 1));
check("0 页也当 1 页 → 空串", f.mhistPager(0, 1) === "", f.mhistPager(0, 1));
const pg = f.mhistPager(5, 2);
check("多页：第一页/上一页/下一页/最后一页四颗都在",
      pg.indexOf("第一页") > 0 && pg.indexOf("上一页") > 0 &&
      pg.indexOf("下一页") > 0 && pg.indexOf("最后一页") > 0);
check("多页：中间页码写着第 2 / 5 页", pg.indexOf("第 2 / 5 页") > 0, pg);
check("多页：当前页的相邻按钮不 disabled",
      /data-page="3"[^>]*>下一页/.test(pg) && !/data-page="3"[^>]*disabled[^>]*>下一页/.test(pg));
check("多页：第 1 页时「第一页」「上一页」是 disabled",
      /data-page="1"[^>]*disabled[^>]*>第一页/.test(f.mhistPager(5, 1)) &&
      /data-page="0"[^>]*disabled[^>]*>上一页/.test(f.mhistPager(5, 1)));
check("多页：最后一页时「下一页」「最后一页」是 disabled",
      /data-page="5"[^>]*disabled[^>]*>最后一页/.test(f.mhistPager(5, 5)));

if (failed) { console.log("\n共 " + failed + " 条不通过"); process.exit(1); }
console.log("\n全绿");
