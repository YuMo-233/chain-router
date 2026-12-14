// 「取消冷却」按钮的前端逻辑测试：从 router/page.py 抠出真函数真跑，
// 不复制粘贴——复制的副本测过了，线上那份还能是错的。
// 跑法：node tests/测试_取消冷却.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
const js = src.replace(/\r\n/g, "\n");     // 源码是 CRLF，先归一化
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

// 按大括号配对抠函数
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

const picked = ["esc", "ago", "clearWhy", "healthTag"].map(pick);
const f = new Function(picked.join("\n") +
  "\nreturn {esc, ago, clearWhy, healthTag};")();

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}

console.log("---- 失败提示说人话（clearWhy）----");
// 1) 页面接口的统一形状 {ok:false, errors:[...]} → 取第一条
check("errors 形状取第一条",
  f.clearWhy({ ok: false, errors: ["没有叫「g」的组"] }, 404) === "没有叫「g」的组");

// 2) 老后端/OpenAI 形状 {error:{message}} → 也能取到
check("error 形状取 message",
  f.clearWhy({ error: { message: "请求体不是合法 JSON" } }, 400) === "请求体不是合法 JSON");

// 3) 两种形状并存时 errors 优先
check("errors 优先于 error",
  f.clearWhy({ errors: ["A原因"], error: { message: "B原因" } }, 400) === "A原因");

// 4) errors 是空列表时退回 error
check("空 errors 退回 error",
  f.clearWhy({ errors: [], error: { message: "B原因" } }, 400) === "B原因");

// 5) 403 只接受本机页面：说人话，绝不出现「未知原因」
const w5 = f.clearWhy({}, 403);
check("403 空壳回包说人话", w5.indexOf("127.0.0.1") >= 0 && w5.indexOf("未知原因") < 0, w5);

// 6) 其他没头没脑的状态码：至少把状态码报出来
check("其他状态码报数字", f.clearWhy({}, 500) === "后端回 HTTP 500");

// 7) 回包干脆是 null/undefined 也不炸
check("空对象不炸", typeof f.clearWhy(null, 502) === "string" && f.clearWhy(null, 502).length > 0);
check("undefined 不炸", typeof f.clearWhy(undefined, 200) === "string");

console.log("---- 按钮画在冷却红灯旁边 ----");
const cooling = { left: 42, avoid: false, demote: 0, fails: 2, ok_at: 0,
                  last: "上游 429", id: "provA/modelA" };
const tag = f.healthTag(cooling, "我的组");
check("冷却时画出取消冷却按钮", tag.indexOf('data-act="clear-cooldown"') >= 0, tag);
check("按钮带组名（后端靠它定位）", tag.indexOf('data-group="我的组"') >= 0, tag);
check("按钮带成员 id", tag.indexOf('data-member="provA/modelA"') >= 0, tag);
check("按钮文案是「取消冷却」", tag.indexOf(">取消冷却</button>") >= 0, tag);

// 单参调用（tests/测试_用量展示.js 那样）不能炸，也画不出没组名的按钮
const tag1 = f.healthTag(cooling);
check("单参调用不炸", typeof tag1 === "string" && tag1.length > 0);
check("没有组名就不画按钮", tag1.indexOf('data-act="clear-cooldown"') < 0, tag1);

// 非冷却状态不画这个按钮
const okTag = f.healthTag({ left: 0, avoid: false, demote: 0, fails: 0,
                            ok_at: Date.now()/1000, last: "正常", id: "provA/modelA" }, "我的组");
check("不冷却就不画按钮", okTag.indexOf("clear-cooldown") < 0, okTag);

// 避让（黄灯）不是冷却，也不画按钮
const avoidTag = f.healthTag({ left: 5, avoid: true, demote: 0, fails: 0,
                               ok_at: 0, last: "别处也在用", id: "provA/modelA" }, "我的组");
check("避让不画按钮", avoidTag.indexOf("clear-cooldown") < 0, avoidTag);

console.log("---- 点它会发生什么 ----");
const h0 = body.indexOf('if(act==="clear-cooldown"){');
const h1 = body.indexOf('if(act==="speed-group")');
if (h0 < 0 || h1 < 0 || h1 < h0) throw new Error("page.py 里找不到取消冷却的处理函数");
const handler = body.slice(h0, h1);
check("失败分支才问原因", handler.indexOf("if(!d.ok)") >= 0 && handler.indexOf("clearWhy(d, res.status)") >= 0);
check("处理函数里没有「未知原因」字符串", handler.indexOf('"未知原因"') < 0);
check("回包不是 JSON 也不抛英文错", handler.indexOf("r.json().catch") >= 0);
check("请求体带组名和成员", handler.indexOf("group:b.dataset.group") >= 0 &&
      handler.indexOf("member:cm") >= 0);
check("缺组名就地返回（不发没组名的请求）",
      handler.indexOf("if(!b.dataset.group) return;") >= 0);
check("发的是 /_clear_cooldown", handler.indexOf('fetch("/_clear_cooldown"') >= 0);
check("成功后重拉状态", handler.indexOf("renderIfIdle()") >= 0);
check("成功提示区分「本来没冷却」", handler.indexOf("was_cooling") >= 0);

console.log("---- 后端路由接上了吗 ----");
const srv = fs.readFileSync(path.join(__dirname, "..", "router", "server.py"), "utf8");
check("有 /_clear_cooldown 分发", srv.indexOf('path == "/_clear_cooldown"') >= 0);
check("有 clear_cooldown_route 方法", srv.indexOf("def clear_cooldown_route") >= 0);
check("复用 settle 的手动分支", srv.indexOf("HEALTH.settle(member, True") >= 0 &&
      srv.indexOf("manual=True") >= 0);
check("同一 origin 才放行", /path == "\/_clear_cooldown"[\s\S]{0,200}same_origin_ok\(\)/.test(srv));

console.log("\n失败 " + failed + " 项");
process.exitCode = failed ? 1 : 0;
