// 「原始回复」按钮与查看弹层的纯函数测试：直接从 router/page.py 里抠真函数跑。
// 钉三件事：
// 1. 有 id 的调用行出 data-act="rawview" 按钮，没 id 的只出破折号不出按钮；
//    按钮上的 id 一律过 esc，拼不出能注进 HTML 的东西。
// 2. 非流式整包按 JSON 缩进展示（解析不了就原样 + 说明）；流式段按 Item 519
//    拼装成最终形态：思考/正文/工具调用各归各位块标注，finish_reason、usage、
//    [DONE] 关键标识不剔除，认不出的帧兜底原样、一行不丢。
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
               "rawAssembleStream", "rawStreamBodyHtml", "rawBlkHtml", "rawToolsHtml",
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

console.log("---- rawSegHtml：非流式整包缩进 ----");
const plainSeg = { kind: "plain", member: "v1/m1", text: '{"b":1,"a":[1,2]}' };
const ph = f.rawSegHtml(plainSeg, 0, 1);
check("合法 JSON 被缩进（出现换行）", ph.indexOf("\n") > 0);
check("缩进提示在", ph.indexOf("已按 JSON 缩进展示") > 0);
check("缩进不改内容（键都还在，esc 后引号变 &quot;）", ph.indexOf('&quot;b&quot;') > 0);
const badJson = { kind: "plain", member: "v1/m1", text: "not json at all" };
const bh = f.rawSegHtml(badJson, 0, 1);
check("解析不了就原样", bh.indexOf("not json at all") > 0);
check("原样有说明", bh.indexOf("不是标准 JSON") > 0);
console.log("---- rawAssembleStream：各归各位（纯函数，Item 519） ----");
function frame(delta, finish, extra){
  var o={id:"c1",model:"m1",choices:[{index:0,delta:delta,finish_reason:finish||null}]};
  if(extra) for(var k in extra) o[k]=extra[k];
  return "data: " + JSON.stringify(o);
}
const sse = [
  ": ping", "",
  frame({reasoning_content:"先想想"}), "",
  frame({reasoning_content:"想好了"}), "",
  frame({content:"你"}),
  frame({content:"好"}), "",
  frame({tool_calls:[{index:0,id:"call_1",function:{name:"get_weather",arguments:'{"city":"'}}]}),
  frame({tool_calls:[{index:0,function:{arguments:'北京"}'}}]}), "",
  frame({}, "tool_calls", {usage:{prompt_tokens:9,completion_tokens:3}}), "",
  "data: [DONE]", ""
].join("\n");
const a = f.rawAssembleStream(sse);
check("reasoning_content 碎片拼成连贯思考", a.think === "先想想想好了", JSON.stringify(a.think));
check("content 碎片拼成连贯正文", a.content === "你好", JSON.stringify(a.content));
check("tool_calls 按 index 合并 arguments 碎片",
      a.tools.length === 1 && a.tools[0].name === "get_weather" &&
      a.tools[0].id === "call_1" && a.tools[0].args === '{"city":"北京"}', JSON.stringify(a.tools));
check("finish_reason 收进 meta", a.finish.length === 1 && a.finish[0] === "tool_calls", JSON.stringify(a.finish));
check("usage 收进 meta", !!(a.usage && a.usage.completion_tokens === 3), JSON.stringify(a.usage));
check("[DONE] 标出来", a.done === true);
check("model 露出", a.model === "m1", a.model);
check("注释行进兜底不丢", a.raw.length === 1 && a.raw[0] === ": ping", JSON.stringify(a.raw));
check("帧数/空行计数", a.frames === 8 && a.blank === 7, JSON.stringify({frames:a.frames, blank:a.blank}));
const a1 = f.rawAssembleStream('data: {"choices":[{"index":0,"delta":{"reasoning":"用 reasoning 字段"},"finish_reason":"stop"}]}');
check("reasoning 字段名也认（reasoning_field 可切）", a1.think === "用 reasoning 字段" && a1.finish[0] === "stop");
const a2 = f.rawAssembleStream('data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":1,"id":"c2","function":{"name":"two","arguments":"{}"}}]}}]}\n' +
  'data: {"choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"one","arguments":"{}"}}]}}]}');
check("多个工具调用按各自 index 分开存", a2.tools.length === 2 && a2.tools[0].index === 1 && a2.tools[0].name === "two" && a2.tools[1].name === "one", JSON.stringify(a2.tools));

console.log("---- rawAssembleStream：认不出的帧兜底，不抛错不丢内容 ----");
const a3 = f.rawAssembleStream('data: {"type":"content_block_delta","delta":{"text":"anthropic 形状"}}\nnot json\n');
check("别家协议的帧退化成原样行，不硬认", a3.raw.length === 2 && a3.think === "" && a3.content === "" && a3.tools.length === 0, JSON.stringify(a3.raw));
check("坏 JSON 也不抛不丢", a3.raw[1] === "not json");
const a4 = f.rawAssembleStream("");
check("空文本不炸、各字段空", a4.think === "" && a4.content === "" && a4.tools.length === 0 && a4.raw.length === 0 && a4.done === false);
const a5 = f.rawAssembleStream(undefined);
check("undefined 也不炸", !!(a5 && a5.raw.length === 0));

console.log("---- rawSegHtml：流式拼装（新口径，Item 519） ----");
const streamSeg = { kind: "stream", member: "v1/m1", text: sse };
const sh = f.rawSegHtml(streamSeg, 1, 3);
check("段头报序号", sh.indexOf("段 2 / 3") > 0, sh.slice(0, 200));
check("段头报成员", sh.indexOf("v1/m1") > 0);
check("段头是拼装口径，不再是逐行原样", sh.indexOf("流式帧（拼装成最终形态）") > 0 && sh.indexOf("逐行原样") < 0);
check("思考块标出来、内容连贯", sh.indexOf("rawblk think") > 0 && sh.indexOf("思考（reasoning_content）") > 0 && sh.indexOf("先想想想好了") > 0);
check("正文块标出来、内容连贯", sh.indexOf("rawblk body") > 0 && sh.indexOf("正文（content）") > 0 && sh.indexOf("你好") > 0);
check("工具调用块标出来（名字、拼好的 arguments）", sh.indexOf("工具调用（tool_calls）") > 0 && sh.indexOf("get_weather") > 0 && sh.indexOf("北京") > 0);
check("关键标识不剔除：finish_reason 露出", sh.indexOf("finish_reason=tool_calls") > 0);
check("关键标识不剔除：usage 露出", sh.indexOf("completion_tokens") > 0);
check("关键标识不剔除：[DONE] 露出", sh.indexOf("[DONE] 已收到") > 0);
check("注释行进兜底原样区（不丢内容）", sh.indexOf(": ping") > 0 && sh.indexOf("rawother") > 0);
check("块内容过 esc（引号变 &quot;）", sh.indexOf("&quot;") >= 0);
const weirdSeg = { kind: "stream", member: "v1/m1", text: [": ping", "", 'data: {"x":1}', "", "data: [DONE]", "", ""].join("\n") };
const wh = f.rawSegHtml(weirdSeg, 1, 3);
check("认不出的帧也进兜底原样区", wh.indexOf("{&quot;x&quot;:1}") > 0 && wh.indexOf(": ping") > 0, wh.slice(0, 200));
check("没给 finish_reason 也如实说", wh.indexOf("finish_reason=(上游没给)") > 0);
check("帧数如实报（只有 [DONE] 算认出来的）", wh.indexOf("数据帧 1 条") > 0);
const evilSeg = { kind: "stream", member: "m", text: frame({content:"<img src=x onerror=alert(1)>"}, "stop") };
const eh = f.rawSegHtml(evilSeg, 0, 1);
check("正文里的 < 被转义，注入不进去", eh.indexOf("<img") < 0 && eh.indexOf("&lt;img") > 0, eh.slice(0, 300));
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
