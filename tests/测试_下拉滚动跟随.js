// 「添加模型 / 添加子组」下拉的滚动回归：页面滚动时两个下拉都不关闭，
// 按各自输入框的新位置重新摆位、跟着页面一起移动；面板内部滚轮滚动不算页面滚动。
// 跑法：node 测试_下拉滚动跟随.js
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

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}

// ---- 功能级：滚动重定位后两侧下拉都还开着、且贴着输入框新位置 ----
const win = { innerWidth: 1000, innerHeight: 700 };
const CSS = { escape: function (s) { return String(s); } };
const names = ["placeDropdown", "sdropPlace", "mdropPlace", "mdropRepositionOpen"];
const srcs = names.map(pick);

function sandbox(doc) {
  return new Function("S", "window", "document", "CSS",
    srcs.join("\n") + "\nreturn {" + names.join(",") + "};")(
    { cfg: { chains: {} } }, win, doc, CSS);
}

function mkPanel() {
  return { hidden: false, style: {}, innerHTML: "",
    getBoundingClientRect: function () { return { left: 0, top: 0, width: 0, height: 0, bottom: 0, right: 0 }; } };
}
var mRect = { left: 100, top: 300, width: 280, height: 36, bottom: 336, right: 380 };
var sRect = { left: 460, top: 320, width: 240, height: 36, bottom: 356, right: 700 };
function mkInput(rect) { return { value: "", getBoundingClientRect: function () { return rect; } }; }
var mPanel = mkPanel(), sPanel = mkPanel();
var mInput = mkInput(mRect), sInput = mkInput(sRect);
mPanel.closest = function (sel) {
  return sel === "[data-addrow]" ? { querySelector: function (s) {
    return s === "[data-mdrop]" ? mPanel : (s === "[data-minput]" ? mInput : null); } } : null;
};
sPanel.closest = function (sel) {
  return sel === "[data-subpick]" ? { querySelector: function (s) {
    return s === "[data-suddrop]" ? sPanel : (s === "[data-sudin]" ? sInput : null); } } : null;
};
var doc = { querySelector: function (s) {
  if (s === '[data-mdrop]:not([hidden])') return mPanel;
  if (s === '[data-suddrop]:not([hidden])') return sPanel;
  return null; } };
var f = sandbox(doc);

console.log("---- 滚动重定位：两侧下拉都保持打开并跟随输入框 ----");
f.mdropRepositionOpen();
check("重定位不关模型下拉", mPanel.hidden === false, String(mPanel.hidden));
check("重定位不关子组下拉", sPanel.hidden === false, String(sPanel.hidden));
check("模型下拉贴住输入框（top=输入框底边+4）", mPanel.style.top === (mRect.bottom + 4) + "px", mPanel.style.top);
check("子组下拉贴住输入框（top=输入框底边+4）", sPanel.style.top === (sRect.bottom + 4) + "px", sPanel.style.top);

console.log("---- 模拟页面滚动：输入框整体上移 120px 后再重定位 ----");
mRect.top -= 120; mRect.bottom -= 120;
sRect.top -= 120; sRect.bottom -= 120;
f.mdropRepositionOpen();
check("页面滚动后模型下拉跟着输入框移到新位置", mPanel.style.top === (mRect.bottom + 4) + "px", mPanel.style.top);
check("页面滚动后子组下拉跟着输入框移到新位置", sPanel.style.top === (sRect.bottom + 4) + "px", sPanel.style.top);
check("滚动后两侧下拉依然都开着", mPanel.hidden === false && sPanel.hidden === false);

console.log("---- 源码级：滚动监听改重定位、面板内滚动排除语义保留 ----");
const scrollBlock = (body.match(/window\.addEventListener\("scroll", function\(ev\)\{[\s\S]*?\}, true\);/) || [""])[0];
check("找到页面滚动监听（capture 注册）", scrollBlock.length > 0);
check("滚动监听不再关模型下拉", !/mdropCloseOpen/.test(scrollBlock));
check("滚动监听调用 mdropRepositionOpen()", /mdropRepositionOpen\(\);/.test(scrollBlock));
check("面板内部滚动排除保留：模型面板 [data-mdrop]", /ev\.target\.closest\("\[data-mdrop\]"\)/.test(scrollBlock));
check("面板内部滚动排除保留：子组面板 [data-suddrop]", /ev\.target\.closest\("\[data-suddrop\]"\)/.test(scrollBlock));
check("mdropRepositionOpen 在源码中定义一次", (body.match(/function mdropRepositionOpen\(/g) || []).length === 1);
const srcR = pick("mdropRepositionOpen");
check("重定位复用 mdropPlace / sdropPlace", /mdropPlace\(/.test(srcR) && /sdropPlace\(/.test(srcR));
check("重定位只认开着的下拉（:not([hidden])）", /\[data-mdrop\]:not\(\[hidden\]\)/.test(srcR) && /\[data-suddrop\]:not\(\[hidden\]\)/.test(srcR));
check("resize 处理保持现状（仍 mdropCloseOpen）", /window\.addEventListener\("resize", mdropCloseOpen\)/.test(body));
check("mdropCloseOpen 仍定义（resize 用）", /function mdropCloseOpen\(/.test(body));

if (failed) { console.log("\n共 " + failed + " 条不通过"); process.exit(1); }
console.log("\n全绿");
