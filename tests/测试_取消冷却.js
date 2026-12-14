// 「取消冷却」失败提示的前端逻辑测试：从 router/page.py 抠出真函数真跑，
// 不复制粘贴——复制的副本测过了，线上那份还能是错的。
// 跑法：node tests/测试_取消冷却.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
// 源文件是 CRLF：不先归一化，按 "\n}\n" 找函数尾巴会一个都找不到
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

const i = body.indexOf("function clearWhy(");
if (i < 0) throw new Error("page.py 里找不到 clearWhy");
const j = body.indexOf("\n}\n", i) + 3;
const clearWhy = new Function(body.slice(i, j) + "\nreturn clearWhy;")();

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra ? "  " + extra : ""));
  if (!cond) failed++;
}

// 1) 页面接口的统一形状 {ok:false, errors:[...]} → 取第一条
check("errors 形状取第一条",
  clearWhy({ ok: false, errors: ["没有叫「g」的组"] }, 404) === "没有叫「g」的组");

// 2) 老后端/OpenAI 形状 {error:{message}} → 也能取到
check("error 形状取 message",
  clearWhy({ error: { message: "请求体不是合法 JSON" } }, 400) === "请求体不是合法 JSON");

// 3) 两种形状并存时 errors 优先
check("errors 优先于 error",
  clearWhy({ errors: ["A原因"], error: { message: "B原因" } }, 400) === "A原因");

// 4) errors 是空列表时退回 error
check("空 errors 退回 error",
  clearWhy({ errors: [], error: { message: "B原因" } }, 400) === "B原因");

// 5) 403 只接受本机页面：说人话，绝不出现「未知原因」
const w5 = clearWhy({}, 403);
check("403 空壳回包说人话", w5.indexOf("127.0.0.1") >= 0 && w5.indexOf("未知原因") < 0, w5);

// 6) 其他没头没脑的状态码：至少把状态码报出来
check("其他状态码报数字", clearWhy({}, 500) === "后端回 HTTP 500");

// 7) 回包干脆是 null/undefined 也不炸
check("空对象不炸", typeof clearWhy(null, 502) === "string" && clearWhy(null, 502).length > 0);
check("undefined 不炸", typeof clearWhy(undefined, 200) === "string");

// 8) 处理函数本体：只在失败分支用 clearWhy，成功分支照旧清零倒计时
const h0 = body.indexOf('if(act==="clear-cooldown"){');
const h1 = body.indexOf('if(act==="speed-group")');
if (h0 < 0 || h1 < 0 || h1 < h0) throw new Error("page.py 里找不到取消冷却的处理函数");
const handler = body.slice(h0, h1);
check("失败分支才问原因", handler.indexOf("if(!d.ok)") >= 0 && handler.indexOf("clearWhy(d, res.status)") >= 0);
check("处理函数里没有「未知原因」字符串", handler.indexOf('"未知原因"') < 0);
check("成功分支照旧本地清零倒计时", handler.indexOf("mm.left=0") >= 0 && handler.indexOf("was_cooling") >= 0);
check("回包不是 JSON 也不抛英文错", handler.indexOf("r.json().catch") >= 0);

console.log("\n失败 " + failed + " 项");
process.exitCode = failed ? 1 : 0;
