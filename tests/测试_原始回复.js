// 「原始回复」按钮与查看弹层的纯函数测试：直接从 router/page.py 里抠真函数跑。
// 钉三件事：
// 1. 有 id 的调用行出 data-act="rawview" 按钮，没 id 的只出破折号不出按钮；
//    按钮上的 id 一律过 esc，拼不出能注进 HTML 的东西。
// 2. 非流式整包按 JSON 缩进展示（解析不了就原样 + 说明），流式段永远原样。
// 3. 历史弹层的行（mhistRowHtml）里真的带上了这个按钮——两处表共用一个函数才不漂移。
// 跑法：node 测试_原始回复.js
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
function pickVar(name) {
  const m = body.match(new RegExp("var " + name + "=\\{[\\s\\S]*?\\};"));
  if (!m) throw new Error("page.py 里找不到 var " + name);
  return m[0];
}
const names = ["esc", "fmtB", "rawBtnHtml", "rawSegHtml",
               "mhistRowHtml", "logWhen", "logMeta", "sessCell",
               "tokCell", "tokOf", "tokMissWhy", "tokCacheWhy", "fmtTok",
               "pidNames", "dispName", "fmtMs"];
const S = { rawview: null, mhist: null, meta: { config: { pid_names: {} } } };
const f = new Function("S", "KIND_CN",
  names.map(pick).join("\n") + "\n" + pickVar("KIND_CN") +
  "\nreturn {" + names.join(",") + "};")(S, {});

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}

console.log("---- rawBtnHtml：有 id 出按钮，没 id 出破折号 ----");
const withId = f.rawBtnHtml({ id: "1700000000000-1" });
check("有 id → 有按钮", withId.indexOf("data-act=\"rawview\"") > 0, withId);
check("按钮带 rid", withId.indexOf('data-rid="1700000000000-1"') > 0);
check("按钮文案是 原始回复", withId.indexOf("原始回复") > 0);
check("按钮在 td 里", /^<td>/.test(withId) && /<\/td>$/.test(withId));
const noId = f.rawBtnHtml({ id: "" });
check("没 id → 没按钮", noId.indexOf("<button") < 0, noId);
check("没 id → 有破折号", noId.indexOf("—") > 0);
const missing = f.rawBtnHtml({});
check("缺 id 字段也不炸", missing.indexOf("<button") < 0);

console.log("---- rawBtnHtml：rid 过 esc ----");
const evil = f.rawBtnHtml({ id: '<img src=x onerror=alert(1)>' });
check("恶意 id 里的 < 被转义", evil.indexOf("<img") < 0 && evil.indexOf("&lt;img") > 0, evil);

console.log("---- rawSegHtml：非流式缩进、流式原样 ----");
const plainSeg = { kind: "plain", member: "v1/m1", text: '{"b":1,"a":[1,2]}' };
const ph = f.rawSegHtml(plainSeg, 0, 1);
check("合法 JSON 被缩进（出现换行）", ph.indexOf("\n") > 0);
check("缩进提示在", ph.indexOf("已按 JSON 缩进展示") > 0);
check("缩进不改内容（键都还在，esc 后引号变 &quot;）", ph.indexOf('&quot;b&quot;') > 0);
const badJson = { kind: "plain", member: "v1/m1", text: "not json at all" };
const bh = f.rawSegHtml(badJson, 0, 1);
check("解析不了就原样", bh.indexOf("not json at all") > 0);
check("原样有说明", bh.indexOf("不是标准 JSON") > 0);
const streamSeg = { kind: "stream", member: "v1/m1", text: ': ping\n\ndata: {"x":1}\n\ndata: [DONE]\n\n' };
const sh = f.rawSegHtml(streamSeg, 1, 3);
check("流式段原样（注释行还在）", sh.indexOf(": ping") > 0);
check("流式段不做 JSON 缩进说明", sh.indexOf("缩进展示") < 0);
check("段头报序号", sh.indexOf("段 2 / 3") > 0, sh.slice(0, 200));
check("段头报成员", sh.indexOf("v1/m1") > 0);
const mh = f.rawSegHtml({ kind: "plain", text: "{}" }, 0, 1);
check("没成员的段头不拖尾巴", mh.indexOf("非流式整包</span>") > 0, mh.slice(0, 120));

console.log("---- fmtB ----");
check("小字节", f.fmtB(512) === "512 B", f.fmtB(512));
check("KB 一位小数", f.fmtB(2048) === "2.0 KB", f.fmtB(2048));
check("MB 两位小数", f.fmtB(5 * 1024 * 1024) === "5.00 MB", f.fmtB(5 * 1024 * 1024));
check("非法值当 0", f.fmtB(undefined) === "0 B", f.fmtB(undefined));

console.log("---- 历史弹层的行真的带按钮（两处表共用） ----");
const row = f.mhistRowHtml({ id: "R1", ts: 0, time: "10:00:00", member: "v1/m1", group: "g",
  sess: "s1", semoji: "🐶", result: "成功", ms: 820, ok: true,
  attempts: [{ ok: true }], tin: 1, tout: 2, ttot: 3, tcache: 0 });
check("mhistRowHtml 带 rawview 按钮", row.indexOf('data-act="rawview"') > 0 && row.indexOf("原始回复") > 0);
check("行里不出现 NaN / undefined", !/NaN|undefined/.test(row));

console.log("\n失败 " + failed + " 项");
process.exit(failed ? 1 : 0);
