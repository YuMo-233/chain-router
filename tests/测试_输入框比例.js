// 加入模型 / 加入子组 两个输入框宽度比回归：钉死为 3:2（加入模型更宽）。
// 这两个输入框分属不同 addblock，单靠 flex:1 挤出来比例不可控，改成确定宽度。
// 本仓 JS 测试是解析 page.py 源码的静态断言，不跑真实 DOM。
// 跑法：node 测试_输入框比例.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8").replace(/\r\n/g, "\n");

// 找出三个 .mwrap 容器里，分别紧跟 加入模型输入框(data-minput) 与 加入子组输入框(data-sudin) 的那两个。
const re = /class="mwrap" style="([^"]*)"/g;
let m;
const found = {};
while ((m = re.exec(src)) !== null) {
  const after = src.slice(m.index + m[0].length, m.index + m[0].length + 300);
  if (/data-minput/.test(after)) found.model = m[1];
  else if (/data-sudin/.test(after)) found.sub = m[1];
}

function widthOf(style) {
  const mm = /(?:^|;)\s*width\s*:\s*([0-9.]+)px/.exec(style || "");
  return mm ? parseFloat(mm[1]) : null;
}

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}

check("找到 加入模型 输入框的 .mwrap", found.model !== undefined, String(found.model));
check("找到 加入子组 输入框的 .mwrap", found.sub !== undefined, String(found.sub));

const wModel = widthOf(found.model);
const wSub = widthOf(found.sub);
check("加入模型 输入框有确定宽度(px)", wModel !== null, String(wModel));
check("加入子组 输入框有确定宽度(px)", wSub !== null, String(wSub));

// 两个都必须是确定宽度(flex:none)，不能再靠 flex:1 挤。
check("加入模型 .mwrap 用 flex:none 定宽", /flex:none/.test(found.model || ""), String(found.model));
check("加入子组 .mwrap 用 flex:none 定宽", /flex:none/.test(found.sub || ""), String(found.sub));

// 核心：宽度比恒为 3:2，加入模型更宽。
if (wModel !== null && wSub !== null) {
  const ratio = wModel / wSub;
  check("宽度比 = 3:2（加入模型:加入子组 = 3:2）", Math.abs(ratio - 1.5) < 1e-9, wModel + ":" + wSub + " = " + ratio);
  check("加入模型 比 加入子组 宽", wModel > wSub, wModel + " > " + wSub);
} else {
  check("宽度比 = 3:2", false, "宽度没取到");
}

if (failed) { console.log("\n共 " + failed + " 条不通过"); process.exit(1); }
console.log("\n全绿");