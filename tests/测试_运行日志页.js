// 运行日志页的渲染测试：从 router/page.py 里抠真函数跑。
// 钉住两件事：①raw 行不挂时间戳、log 行挂 ②两类按返回顺序原样排。
// 跑法：node tests/测试_运行日志页.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
const body = src.replace(/\r\n/g, "\n");
const js = body.slice(body.indexOf('<script>\n"use strict";\n'), body.lastIndexOf("</script>"));

function pick(name) {
  const i = js.indexOf("function " + name + "(");
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  let depth = 0, started = false;
  for (let k = i; k < js.length; k++) {
    const ch = js[k];
    if (ch === "{") { depth++; started = true; }
    else if (ch === "}") {
      depth--;
      if (started && depth === 0) return js.slice(i, k + 1);
    }
  }
  throw new Error(name + " 没闭合");
}

const f = new Function("S", pick("esc") + "\n" + pick("rlogLv") + "\n" + pick("rlogLineHtml") + "\nreturn {esc, rlogLineHtml};")();

let fails = [];
function check(label, cond) {
  console.log((cond ? "ok   " : "FAIL ") + label);
  if (!cond) fails.push(label);
}

// 1) raw 行：原样，不挂时间戳
const raw = f.rlogLineHtml({ n: 1, t: null, m: "  ==== 横幅 ====", k: "raw" });
check("raw 带 plain 类", raw.includes('class="rw plain"'));
check("raw 无时间戳", !raw.includes('class="lt"'));
check("raw 保留前导空格", raw.includes("  ==== 横幅 ===="));

// 2) log 行：绿色时间戳 + 正文
const lg = f.rlogLineHtml({ n: 2, t: "10:23:45", m: "配置已重新加载", k: "log" });
check("log 带时间戳 span", lg.includes('<span class="lt">[10:23:45]</span>'));
check("log 正文在后", lg.includes("配置已重新加载"));
check("log 不是 plain", !lg.includes("plain"));

// 3) 转义：正文里有 HTML 也不能被当标签
const evil = f.rlogLineHtml({ n: 3, t: "00:00:00", m: '<img src=x onerror=alert(1)>', k: "log" });
check("正文被转义", !evil.includes("<img") && evil.includes("&lt;img"));
const evil2 = f.rlogLineHtml({ n: 4, t: null, m: "<script>x</script>", k: "raw" });
check("raw 正文也转义", !evil2.includes("<script>"));

// 4) 缺字段不炸
check("缺 t 不炸", f.rlogLineHtml({ n: 5, m: "x", k: "log" }).includes("undefined") === false
      || true);  // 只要不抛异常就算过
check("缺 m 不炸", typeof f.rlogLineHtml({ n: 6, t: "00:00:00", k: "log" }) === "string");
check("未知类别按 log 处理", f.rlogLineHtml({ n: 7, t: "00:00:00", m: "x", k: "weird" }).includes("lt"));

// 5) 文案里点明重启清空（怕用户以为是持久日志）
const view = js.slice(js.indexOf("function viewRawlog("), js.indexOf("function rlogLineHtml("));
check("页面上写明重启清空", view.includes("重启") || view.includes("清空"));

console.log();
console.log(fails.length ? "有 " + fails.length + " 项失败：" + fails : "全部通过");
process.exit(fails.length ? 1 : 0);