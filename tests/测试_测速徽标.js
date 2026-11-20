// 测速徽标的渲染测试：直接从 router/page.py 里抠真函数跑。
// 钉的是一件事——**没有手动读数就别画那一格**，画出来就是
// 「undefined tok/s」+ 悬停「整轮 NaN 秒吐出 undefined 个 token」。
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

const names = ["esc", "agoText", "speedOf", "speedTitle", "spdHas", "spdClass", "spdText",
               "autoOf", "autoSpdClass", "autoSpdText", "autoSpdTitle", "spdHtml"];
const S = { state: { speed: {} } };
const f = new Function("S", names.map(pick).join("\n") +
  "\nreturn {" + names.join(",") + "};")(S);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}
function setSpeed(obj) { S.state.speed = obj; }
// 渲染出来的东西里出现这两个词，就说明又拼出了 NaN / undefined
function dirty(s) { return /NaN|undefined/.test(s); }

console.log("---- 只有自动读数的空壳：不许画手动徽标 ----");
setSpeed({ "m1": { auto: { tps: 60, n: 12, est: false, at: 1795118353 } } });
let v = f.speedOf("m1");
check("spdHas：空壳没有手动读数", f.spdHas(v) === false);
check("spdClass：给 none，不冒充档位", f.spdClass(v) === "spd none", f.spdClass(v));
check("spdText：一个字都不写", f.spdText(v) === "", JSON.stringify(f.spdText(v)));
let html = f.spdHtml("m1");
check("spdHtml：不渲染手动那格", html.indexOf("data-spd=") < 0, html);
check("spdHtml：自动那格照常", html.indexOf("data-autospd") >= 0 && html.indexOf("60") >= 0, html);
check("拼出来没有 NaN / undefined", !dirty(html + f.speedTitle(v)));

console.log("---- 正常手动读数 ----");
const GOOD = { tps: 40.9, ms: 1442, tok: 59, est: false, at: 1795118353, mode: "流式" };
setSpeed({ "m2": GOOD });
check("spdHas 认它", f.spdHas(GOOD) === true);
check("徽标写 40.9 tok/s", f.spdText(GOOD) === "40.9 tok/s", f.spdText(GOOD));
check("档位 fast（≥40）", f.spdClass(GOOD) === "spd fast", f.spdClass(GOOD));
let t = f.speedTitle(GOOD);
check("标题写清整轮 1.4 秒 / 59 个 token",
      t.indexOf("整轮 1.4 秒吐出 59 个 token") >= 0, t.split("\n")[0]);
check("标题没有 NaN / undefined", !dirty(t));
html = f.spdHtml("m2");
check("spdHtml 渲染手动那格", html.indexOf("data-spd=") >= 0 && html.indexOf("40.9 tok/s") >= 0, html);

console.log("---- 手改坏/半截记录：有 tps 缺 ms ----");
const HALF = { tps: 50, tok: 40 };
check("spdHas 仍认（tps 在）", f.spdHas(HALF) === true);
t = f.speedTitle(HALF);
check("标题不拼「整轮 NaN 秒」", !dirty(t) && t.indexOf("读数不完整") >= 0, t.split("\n")[0]);
check("半截记录也不写 usage 来源那行", t.indexOf("上游自己报的 usage") < 0, t);

console.log("---- 失败 / 样本太小 / 空对象 ----");
check("失败记录：徽标写测速失败", f.spdText({ err: "HTTP 429" }) === "测速失败");
check("失败记录：红色档", f.spdClass({ err: "HTTP 429" }) === "spd bad");
check("样本太小：不显示数字", f.spdText({ tps: 11000, weak: true }) === "样本太小");
check("样本太小：weak 档", f.spdClass({ tps: 11000, weak: true }) === "spd weak");
check("空对象：什么都没有", f.spdText({}) === "" && f.spdClass({}) === "spd none");
check("没有这个成员的读数：empty", f.spdText(null) === "" && f.spdClass(null) === "spd none");
setSpeed({});
html = f.spdHtml("nobody");
check("查不到的成员不渲染手动格", html.indexOf("data-spd=") < 0, html);

console.log("---- 档位分界 ----");
check("3.5 → slow", f.spdClass({ tps: 3.5, ms: 1000, tok: 40 }) === "spd slow");
check("20 → 中档（不着色）", f.spdClass({ tps: 20, ms: 1000, tok: 40 }) === "spd ", f.spdClass({ tps: 20 }));
check("150 → fast", f.spdClass({ tps: 150, ms: 1000, tok: 40 }) === "spd fast");

console.log(failed ? "\n" + failed + " 项失败" : "\n全部通过");
process.exit(failed ? 1 : 0);
