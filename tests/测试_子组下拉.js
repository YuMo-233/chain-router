// 「加入子组」下拉的摆放回归：钉死 fixed 定位与视口内可见，别让卡片 overflow 再裁掉。
// 同时确认模型侧 [data-mdrop] 与子组侧 [data-suddrop] 共用同一套摆放语义。
// 跑法：node 测试_子组下拉.js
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

const names = ["esc", "reachGroups", "subPickList", "placeDropdown", "sdropPlace", "mdropPlace", "sdropRefresh"];
const srcs = names.map(pick);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}

const win = { innerWidth: 1000, innerHeight: 700 };
const CSS = { escape: function (s) { return String(s); } };
const S = { cfg: { chains: {} } };

function mkEl(rect, opts) {
  opts = opts || {};
  return {
    style: opts.style || {},
    hidden: !!opts.hidden,
    value: opts.value || "",
    dataset: opts.dataset || {},
    innerHTML: "",
    getBoundingClientRect: function () { return rect; },
    querySelector: opts.querySelector || function () { return null; },
    closest: opts.closest || function () { return null; },
  };
}
function px(v) { return parseFloat(String(v).replace("px", "")); }
function mkWrap(panel, inp) {
  return { querySelector: function (sel) {
    if (sel === "[data-suddrop]") return panel;
    if (sel === "[data-sudin]") return inp;
    return null;
  } };
}
function mkRow(panel, inp) {
  return { querySelector: function (sel) {
    if (sel === "[data-mdrop]") return panel;
    if (sel === "[data-minput]") return inp;
    return null;
  } };
}
function mkDoc(wrap, g) {
  const sel = '[data-subpick="' + CSS.escape(g) + '"]';
  return { querySelector: function (s) { return s === sel ? wrap : null; } };
}
function sandbox(doc) {
  return new Function("S", "window", "document", "CSS",
    srcs.join("\n") + "\nreturn {" + names.join(",") + "};")(
    S, win, doc || { querySelector: function () { return null; } }, CSS);
}

console.log("---- 共用摆放：模型侧与子组侧逐字节一致 ----");
var rectP = { left: 120, top: 280, width: 280, height: 34, bottom: 314, right: 400 };
var panelS = mkEl({ left: 0, top: 0, width: 0, height: 0, bottom: 0, right: 0 });
var panelM = mkEl({ left: 0, top: 0, width: 0, height: 0, bottom: 0, right: 0 });
var f = sandbox(null);
f.sdropPlace(mkWrap(panelS, mkEl(rectP)));
f.mdropPlace(mkRow(panelM, mkEl(rectP)));
check("sdropPlace 与 mdropPlace 产出完全一致", JSON.stringify(panelS.style) === JSON.stringify(panelM.style), JSON.stringify(panelM.style));
check("两侧都把面板设为 fixed", panelS.style.position === "fixed" && panelM.style.position === "fixed", panelS.style.position);
check("两侧宽度都对齐输入框", panelS.style.width === rectP.width + "px" && panelM.style.width === rectP.width + "px");

console.log("---- 聚焦即开：sdropRefresh 打开 [data-suddrop] 并 fixed 摆放 ----");
S.cfg.chains = { G: ["@B", "m1"], A: ["m1"], B: ["m2"], D: ["@G"], C: ["m3"] };
var inpRect = { left: 100, top: 300, width: 300, height: 36, bottom: 336, right: 400 };
var panel = mkEl({ left: 0, top: 0, width: 0, height: 0, bottom: 0, right: 0 });
var doc = mkDoc(mkWrap(panel, mkEl(inpRect, { value: "" })), "G");
sandbox(doc).sdropRefresh("G", true);
check("sdropRefresh(true) 后 [data-suddrop] 非 hidden", panel.hidden === false, String(panel.hidden));
check("子组面板被设为 fixed（不被卡片 overflow 裁掉）", panel.style.position === "fixed", panel.style.position);
check("子组面板左侧对齐输入框", panel.style.left === inpRect.left + "px", panel.style.left);
check("子组面板向下弹：top=输入框底边+4", panel.style.top === (inpRect.bottom + 4) + "px", panel.style.top);
check("子组面板下方空间够：bottom 置 auto", panel.style.bottom === "auto", panel.style.bottom);
check("子组面板 maxHeight 收在 90~232", px(panel.style.maxHeight) >= 90 && px(panel.style.maxHeight) <= 232, panel.style.maxHeight);

console.log("---- 面板落在视口内（不被裁、不越界）----");
var contentH = 500; // 假定内容撑满，取 maxHeight 为实际高度
function panelRect(p) {
  var left = px(p.style.left), width = px(p.style.width);
  var mh = px(p.style.maxHeight), h = Math.min(contentH, mh);
  var top, bottom;
  if (p.style.top !== "auto") { top = px(p.style.top); bottom = top + h; }
  else { bottom = win.innerHeight - px(p.style.bottom); top = bottom - h; }
  return { left: left, top: top, width: width, bottom: bottom };
}
var pr = panelRect(panel);
check("子组面板左边缘在视口内", pr.left >= 0 && pr.left + pr.width <= win.innerWidth, JSON.stringify(pr));
check("子组面板顶边不越出视口上沿", pr.top >= 0, String(pr.top));
check("子组面板底边不越出视口下沿", pr.bottom <= win.innerHeight, String(pr.bottom));

console.log("---- 下方空间不够时向上弹 ----");
win.innerHeight = 700;
var inpUp = mkEl({ left: 100, top: 600, width: 300, height: 36, bottom: 636, right: 400 });
var panelUp = mkEl({ left: 0, top: 0, width: 0, height: 0, bottom: 0, right: 0 });
sandbox(mkDoc(mkWrap(panelUp, inpUp), "G")).sdropRefresh("G", true);
check("上弹分支：top 置 auto、bottom 已设", panelUp.style.top === "auto" && panelUp.style.bottom !== "auto", panelUp.style.top + "/" + panelUp.style.bottom);
check("上弹分支：bottom = 视口高 - 输入框顶 + 4", panelUp.style.bottom === (700 - 600 + 4) + "px", panelUp.style.bottom);
var prUp = panelRect(panelUp);
check("上弹后面板仍在视口内", prUp.top >= 0 && prUp.bottom <= win.innerHeight, JSON.stringify(prUp));

console.log("---- 源码级：两侧都走 placeDropdown，交互钩子齐全 ----");
var srcS = pick("sdropPlace"), srcM = pick("mdropPlace"), srcP = pick("placeDropdown");
check("placeDropdown 在源码中定义一次", (body.match(/function placeDropdown\(/g) || []).length === 1);
check("placeDropdown 把面板设为 fixed", /panel\.style\.position="fixed"/.test(srcP));
check("sdropPlace 调用 placeDropdown", /placeDropdown\(/.test(srcS));
check("mdropPlace 调用 placeDropdown", /placeDropdown\(/.test(srcM));
check("sdropPlace 自身不再直接写 left/top", !/panel\.style\.(left|top)=/.test(srcS));
check("mdropPlace 自身不再直接写 left/top", !/panel\.style\.(left|top)=/.test(srcM));
check("子组输入框聚焦走 sdropRefresh(true)", /sdropRefresh\(sw2\.getAttribute\("data-subpick"\), true\)/.test(body));
check("子组 Esc 关闭逻辑还在", /ev\.key==="Escape"[\s\S]{0,300}data-suddrop/.test(body));
check("子组上下键选择逻辑还在", /ev\.key==="ArrowDown"||ev\.key==="ArrowUp"/.test(body));
check("子组 Enter 加入逻辑还在", /ev\.key==="Enter"[\s\S]{0,300}subPickAddBy/.test(body));
check("点 .mwrap 外收起两侧下拉", /querySelectorAll\("\[data-mdrop\]"\)/.test(body) && /querySelectorAll\("\[data-suddrop\]"\)/.test(body));
check("卡片确有 overflow:hidden（fixed 才能躲开裁剪）", /\.card\{[^}]*overflow:hidden/.test(js));
check("面板 CSS 仍是 absolute（靠 inline fixed 才不被裁）", /\.mdrop\{position:absolute/.test(js));
check("卡片与 .mwrap 无 transform（fixed 不会被祖先拉回）", !/\.card\{[^}]*transform/.test(js) && !/\.mwrap\{[^}]*transform/.test(js));

if (failed) { console.log("\n共 " + failed + " 条不通过"); process.exit(1); }
console.log("\n全绿");
