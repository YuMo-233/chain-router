// 「取消冷却」按钮：从 router/page.py 抠真函数真跑，测完不留副本。
// 跑法：node tests/测试_取消冷却.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
const js = src.replace(/\r\n/g, "\n");     // 源码是 CRLF，先归一化
const body = js.slice(js.indexOf("<script>\n"), js.lastIndexOf("</script>"));

function pick(name) {
  const i = body.indexOf("function " + name + "(");
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  let depth = 0, started = false;
  for (let k = i; k < body.length; k++) {
    const ch = body[k];
    if (ch === "{") { depth++; started = true; }
    else if (ch === "}") { depth--; if (started && depth === 0) return body.slice(i, k + 1); }
  }
  throw new Error(name + " 没闭合");
}

const picked = ["esc", "ago", "healthTag"].map(pick);
const f = new Function(picked.join("\n") + "\nreturn {esc, ago, healthTag};")();

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (cond ? "" : "  " + String(extra)));
  if (!cond) failed++;
}

console.log("---- 冷却时按钮画在红灯旁，且带组名 ----");
const cooling = { left: 42, avoid: false, demote: 0, fails: 2, ok_at: 0,
                  last: "上游 429", id: "provA/modelA" };
const tag = f.healthTag(cooling, "我的组");
check("画出取消冷却按钮", tag.indexOf('data-act="clear-cooldown"') >= 0, tag);
check("按钮带组名（后端靠它定位）", tag.indexOf('data-group="我的组"') >= 0, tag);
check("按钮带成员 id", tag.indexOf('data-member="provA/modelA"') >= 0, tag);
check("按钮文案是取消冷却", tag.indexOf(">取消冷却</button>") >= 0, tag);

console.log("---- 组名要过 esc，不能直接拼进去 ----");
const evil = f.healthTag(cooling, 'a"b<c>&d');
check("组名里的引号被转义", evil.indexOf('data-group="a&quot;b&lt;c&gt;&amp;d"') >= 0, evil);
check("组名没原样漏进属性", evil.indexOf('data-group="a"b<c>&d"') < 0, evil);

console.log("---- 没有组名/CSS 类名不该崩 ----");
const tag1 = f.healthTag(cooling);
check("单参调用不炸", typeof tag1 === "string" && tag1.length > 0, tag1);
check("没有组名就不画按钮（画了后端也没法定位）",
      tag1.indexOf("clear-cooldown") < 0, tag1);
check("没有 id 也不画按钮",
      f.healthTag({ left: 9, avoid: false, demote: 0, fails: 1, ok_at: 0, last: "x" }, "我的组")
        .indexOf("clear-cooldown") < 0);

console.log("---- 不该画的情形一个都不能画 ----");
const okTag = f.healthTag({ left: 0, avoid: false, demote: 0, fails: 0,
                            ok_at: Date.now() / 1000, last: "正常", id: "provA/modelA" }, "我的组");
check("不冷却就不画按钮", okTag.indexOf("clear-cooldown") < 0, okTag);
const avoidTag = f.healthTag({ left: 5, avoid: true, demote: 0, fails: 0,
                               ok_at: 0, last: "别处也在用", id: "provA/modelA" }, "我的组");
check("避让（黄灯）不画按钮", avoidTag.indexOf("clear-cooldown") < 0, avoidTag);

console.log("---- 点击处理函数把组名发出去了吗 ----");
const h0 = body.indexOf('if(act==="clear-cooldown"){');
const h1 = body.indexOf('if(act==="speed-group")');
if (h0 < 0 || h1 < 0 || h1 < h0) throw new Error("page.py 里找不到取消冷却的处理函数");
const handler = body.slice(h0, h1);
check("请求体带 group 和 member",
      handler.indexOf("group:b.dataset.group") >= 0 && handler.indexOf("member:cm") >= 0);
check("发的是 /_clear_cooldown", handler.indexOf('fetch("/_clear_cooldown"') >= 0);
check("只读 errors[0]，没有 d.error 兜底",
      handler.indexOf("d.errors") >= 0 && handler.indexOf("d.error.") < 0 &&
      handler.indexOf("d.error[") < 0, handler);
check("成功后重绘并区分本来没冷却",
      handler.indexOf("renderIfIdle()") >= 0 && handler.indexOf("was_cooling") >= 0);

console.log("---- 后端路由接上了吗 ----");
const srv = fs.readFileSync(path.join(__dirname, "..", "router", "server.py"), "utf8");
check("有 /_clear_cooldown 分发", srv.indexOf('path == "/_clear_cooldown"') >= 0);
check("有 clear_cooldown_route 方法", srv.indexOf("def clear_cooldown_route") >= 0);
check("有共享的 admin_bad", srv.indexOf("def admin_bad") >= 0);
const route = srv.slice(srv.indexOf("def clear_cooldown_route"),
                        srv.indexOf("def export_config"));
check("失败分支全走 admin_bad，不再走 fail()",
      route.indexOf("self.admin_bad(") >= 0 && route.indexOf("self.fail(") < 0, route);
check("成功分支照旧返回 was_cooling",
      route.indexOf("HEALTH.clear_cooldown(member)") >= 0 &&
      route.indexOf("was_cooling") >= 0);
check("同一 origin 才放行",
      /path == "\/_clear_cooldown"[\s\S]{0,200}same_origin_ok\(\)/.test(srv));

console.log("\n失败 " + failed + " 项");
process.exitCode = failed ? 1 : 0;