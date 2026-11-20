// 「最近调用」token 列 + 「高级」面板折叠状态的前端逻辑测试。
// 函数直接从 router/page.py 里抠出来跑，不复制副本——复制的那份测过了，
// 线上那份还能是错的。
// 跑法：node 测试_用量展示.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
const js = src.replace(/\r\n/g, "\n");     // 源码是 CRLF，先归一化
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

// 按大括号配对抠函数：这几个函数里有正则 {3}，但它成对出现，不影响计数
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

const picked = ["esc", "ago", "healthTag", "fmtTok", "tokOf", "tokMissWhy", "tokCell", "advOpenAttr"].map(pick);
const S = { advOpen: false };
const f = new Function("S", picked.join("\n") +
  "\nreturn {esc, ago, healthTag, fmtTok, tokOf, tokMissWhy, tokCell, advOpenAttr};")(S);

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra !== undefined ? "  " + extra : ""));
  if (!cond) failed++;
}

console.log("---- 数字格式 ----");
check("千位分隔", f.fmtTok(1240) === "1,240", f.fmtTok(1240));
check("十万级也分隔", f.fmtTok(123456) === "123,456", f.fmtTok(123456));
check("小数字原样", f.fmtTok(40) === "40", f.fmtTok(40));
check("0 也是 0（不是空）", f.fmtTok(0) === "0", f.fmtTok(0));
check("null 返回空串（交给「—」）", f.fmtTok(null) === "" && f.fmtTok(undefined) === "");
check("非数字不硬转", f.fmtTok("abc") === "");
check("小数四舍五入", f.fmtTok(12.6) === "13", f.fmtTok(12.6));

console.log("---- 三个数怎么取 ----");
let t = f.tokOf({ tin: 1200, tout: 40, ttot: 1240 });
check("上游全报：照抄", t.tin === 1200 && t.tout === 40 && t.tot === 1240, JSON.stringify(t));
t = f.tokOf({ tin: 7, tout: 5 });
check("没报合计：自己加", t.tot === 12, JSON.stringify(t));
t = f.tokOf({ tok: 77 });
check("老记录：输出还在，输入/合计是空", t.tout === 77 && t.tin === null && t.tot === null,
      JSON.stringify(t));
check("什么都没有：返回 null（整行显示 —）",
      f.tokOf({}) === null && f.tokOf({ ok: false }) === null);

console.log("---- 空格子为什么空 ----");
check("失败请求说「没跑完」",
      f.tokMissWhy({ ok: false }).indexOf("没跑完") >= 0, f.tokMissWhy({ ok: false }));
check("老记录说「早于 token 统计」",
      f.tokMissWhy({ ok: true, tok: 77 }).indexOf("早于") >= 0,
      f.tokMissWhy({ ok: true, tok: 77 }));
check("上游没报就说没报",
      f.tokMissWhy({ ok: true }).indexOf("报用量") >= 0, f.tokMissWhy({ ok: true }));

console.log("---- 单元格 ----");
let cell = f.tokCell(1240, "tokio", { ok: true }, "输入");
check("有数：右对齐 + 数字", cell.indexOf('class="num tokio"') >= 0 && cell.indexOf("1,240") >= 0, cell);
check("有数：悬停说出是什么", cell.indexOf("输入 1240 token") >= 0, cell);
cell = f.tokCell(null, "tokio", { ok: false }, "输出");
check("没数：显示「—」不是 0", cell.indexOf("—") >= 0 && cell.indexOf(">0<") < 0, cell);
check("没数：悬停说原因", cell.indexOf("没跑完") >= 0, cell);
cell = f.tokCell(30, "tokio", { ok: true, est: true }, "输出", true);
check("估算值带「≈」", cell.indexOf("≈30") >= 0, cell);
check("估算值悬停说明是估的", cell.indexOf("按字数估") >= 0, cell);
cell = f.tokCell(1240, "tot", { ok: true }, "合计");
check("合计单独一档样式（加粗）", cell.indexOf('class="num tot"') >= 0, cell);

console.log("---- 「高级」面板的展开状态 ----");
check("默认收起", f.advOpenAttr() === "");
S.advOpen = true;
check("展开后带 open 属性", f.advOpenAttr() === " open", JSON.stringify(f.advOpenAttr()));
S.advOpen = false;
check("再收回去", f.advOpenAttr() === "");

console.log("---- 排队尾状态不再闪回「未测试」 ----");
let tag = f.healthTag({ left: 0, avoid: false, demote: 55, fails: 0, ok_at: 0, last: "刚抖了一下" });
check("抖动后接黄灯排队尾", tag.indexOf("排队尾 55 秒") >= 0 && tag.indexOf("tag warn") >= 0, tag);
check("不再掉回未测试", tag.indexOf("未测试") < 0, tag);
check("倒计时带排队尾字样", tag.indexOf('data-coolword="排队尾"') >= 0, tag);
tag = f.healthTag({ left: 3, avoid: true, demote: 58, fails: 0, ok_at: 0, last: "刚抖了一下" });
check("暂让期内仍显示暂让", tag.indexOf("暂让 3 秒") >= 0, tag);
tag = f.healthTag({ left: 0, avoid: false, demote: 0, fails: 0, ok_at: 0, last: "" });
check("真没测过才显示未测试", tag.indexOf("未测试") >= 0, tag);
tag = f.healthTag({ left: 0, avoid: false, demote: 0, fails: 0, ok_at: Date.now()/1000, last: "正常" });
check("排队尾结束后成功过的显示可用", tag.indexOf("可用") >= 0 && tag.indexOf("排队尾") < 0, tag);

console.log("---- 接线（静态）：状态真的接到那个 details 上了吗 ----");
check("面板有 id=advbox 且把状态写回", /id="advbox"'\+advOpenAttr\(\)/.test(body));
check("点 summary 时先记下预期状态", /S\.advOpen = !s\.parentNode\.open/.test(body));
check("toggle 监听挂在捕获阶段（toggle 不冒泡）",
      /addEventListener\("toggle", function\(ev\)\{[\s\S]{0,200}?\}, true\);/.test(body));

console.log("---- 表结构与列数对得上 ----");
// 表头十列，顺序就是页面上看到的顺序（四列 token 在耗时之后，缓存夹在输出和合计之间）
check("表头把输入/输出/缓存/合计排在耗时之后",
      /<th class="num">耗时<\/th>'\+[\s\S]{0,400}?>输入<\/th>[\s\S]{0,200}?>输出<\/th>[\s\S]{0,300}?>缓存<\/th>[\s\S]{0,200}?>合计<\/th>/.test(body));
// 每行四个 token 格子（输入/输出/缓存/合计），少一个就说明漏渲染了。
// 只数「最近调用」表（viewOverview）：成员历史弹层那张表也用同样的四格，
// 全文件数会把两张表算成 8。
const ov = pick("viewOverview");
check("最近调用表每行 4 个 token 格子",
      (ov.match(/tokCell\(tk&&tk\./g) || []).length === 4,
      (ov.match(/tokCell\(tk&&tk\./g) || []).length);
// 明细行要横跨全部十列，否则底色只铺一半
check("明细行 colspan 跟着列数", body.includes('td colspan="10"'));

console.log(failed ? "\n" + failed + " 项失败" : "\n全部通过");
process.exit(failed ? 1 : 0);
