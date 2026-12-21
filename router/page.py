"""page：状态页前端（单页 HTML，纯字符串常量）。"""
PAGE_TPL = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>路由组 · 控制台</title>
<style>
:root{
  --bg:#f5f6f8; --card:#fff; --line:#e5e7eb; --line2:#f0f1f3;
  --txt:#181c22; --dim:#5b6472; --dim2:#5b6472;
  --brand:#4f46e5; --brand-soft:#eef2ff; --brand-line:#c7d2fe;
  --ok:#15803d; --ok-soft:#e8f5ec;
  --warn:#b45309; --warn-soft:#fff7e6;
  --bad:#b91c1c; --bad-soft:#fdecec;
  --radius:12px;
}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{background:var(--bg);color:var(--txt);
  font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei","PingFang SC",sans-serif;
  -webkit-font-smoothing:antialiased}
button{font:inherit}
code,.mono{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace}

/* ---------- 布局 ---------- */
.app{display:flex;min-height:100vh}
.side{width:216px;flex:none;background:#fff;border-right:1px solid var(--line);
  position:sticky;top:0;height:100vh;display:flex;flex-direction:column;padding:18px 12px}
.brand{display:flex;align-items:center;gap:10px;padding:4px 8px 18px}
.brand .mark{width:30px;height:30px;border-radius:9px;background:var(--brand);
  display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:15px;flex:none}
.brand b{display:block;font-size:14.5px;line-height:1.3}
.brand small{display:block;color:var(--dim2);font-size:11.5px;line-height:1.4}
.nav{display:flex;flex-direction:column;gap:2px}
.nav button{display:flex;align-items:center;gap:9px;border:0;background:none;text-align:left;
  padding:8px 10px;border-radius:8px;color:#374151;cursor:pointer;font-size:13.5px}
.nav button:hover{background:#f3f4f6}
.nav button.on{background:var(--brand-soft);color:var(--brand);font-weight:600}
.nav .ico{width:16px;text-align:center;font-size:13px;opacity:.9}
.sidefoot{margin-top:auto;padding:10px 10px 2px;border-top:1px solid var(--line2);
  font-size:11.5px;color:var(--dim2);display:flex;align-items:center;gap:7px}
.sidefoot .dot{width:7px;height:7px;border-radius:50%;background:#22c55e;flex:none}

.main{flex:1;min-width:0}
.topbar{position:sticky;top:0;z-index:20;background:rgba(245,246,248,.86);
  backdrop-filter:blur(8px);border-bottom:1px solid var(--line);
  padding:16px 34px;display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.topbar h1{font-size:18px;margin:0;font-weight:650;letter-spacing:.2px}
.topbar p{margin:2px 0 0;color:var(--dim);font-size:12.5px}
.topbar .grow{flex:1}
.wrap{max-width:1000px;padding:22px 34px 140px}

/* ---------- 右侧浮动目录 ----------
   每页是一个个卡片，卡片一多就得靠滚。这列小字把当前页的卡片列出来，
   点一下直接跳过去，滚到哪亮到哪。窗口不够宽（<1400px）就整列藏起来，
   宁可不给，也不让它压在内容上。没有条目的页面干脆不出现。 */
.outline{position:fixed;top:96px;left:calc(216px + 1000px + 34px + 24px);width:150px;
  max-height:calc(100vh - 220px);overflow:auto;display:none;z-index:15;
  padding:10px 8px;border-left:1px solid var(--line2);font-size:12.5px;
  scrollbar-width:thin}
.outline.show{display:block}
.outline .oh{font-size:11px;color:var(--dim2);letter-spacing:.4px;margin:0 0 6px 8px}
.outline a{display:flex;align-items:center;gap:6px;padding:5px 8px;border-radius:6px;
  color:var(--dim);text-decoration:none;line-height:1.35;cursor:pointer}
.outline a:hover{background:#eef1f5;color:#374151}
.outline a.on{background:#e8efff;color:#1d4ed8;font-weight:600}
.outline a span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 只有供应商页的导航能拖：把手缩到 12px，平时半隐，悬停才明显 */
.outline a .ogrip{flex:none;width:12px;color:#c3c8d0;cursor:grab;font-size:11px;
  letter-spacing:-1px;user-select:none;touch-action:none}
.outline a:hover .ogrip{color:#8b94a3}
.outline a .ogrip:active{cursor:grabbing}
.outline .sortable-chosen{background:#e8efff}
.outline .sortable-ghost{opacity:.35}
@media(max-width:1399px){.outline{display:none!important}}

/* ---------- 通用元件 ---------- */
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
  margin-bottom:14px;overflow:hidden}
.card-h{display:flex;align-items:center;gap:10px;padding:13px 18px;border-bottom:1px solid var(--line2);flex-wrap:wrap}
.card-h .grow{flex:1}
.card-h b{font-size:14px}
/* 长组名/长供应商名会把头部按钮挤到第二行：截断显示，悬停 title 里有全名 */
.card-h b{min-width:0;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card-h b.mid{font-family:ui-monospace,Consolas,monospace;font-size:13.5px;letter-spacing:0}
.card-b{padding:16px 18px}
.card-b.tight{padding:6px 0}
/* 折叠卡片的标题行：summary 自己就是 .card-h，去掉原生三角箭头，改用自绘的箭头（收起点右、展开转下） */
summary.card-h{cursor:pointer;list-style:none}
summary.card-h::-webkit-details-marker{display:none}
summary.card-h>b::before{content:"▸";display:inline-block;width:12px;margin-right:6px;color:var(--dim2);
  transition:transform .15s}
details[open]>summary.card-h>b::before{transform:rotate(90deg)}
.dim{color:var(--dim)}
.dim2{color:var(--dim2)}
.mono{font-size:12.5px;word-break:break-all}
.grow{flex:1}

.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;
  height:34px;padding:0 13px;border:1px solid #d5d9df;background:#fff;color:#374151;
  border-radius:8px;cursor:pointer;font-size:13px;white-space:nowrap;transition:.12s}
.btn:hover{background:#f9fafb;border-color:#b8bec7}
.btn:active{transform:translateY(.5px)}
.btn:disabled{opacity:.55;cursor:default;transform:none}
.btn.primary{background:var(--brand);border-color:var(--brand);color:#fff;font-weight:600}
.btn.primary:hover{background:#4338ca;border-color:#4338ca}
.btn.ghost{border-color:transparent;background:transparent;color:var(--dim)}
.btn.ghost:hover{background:#eef0f3;color:#374151}
.btn.danger{color:var(--bad);border-color:#f1cfcf}
.btn.danger:hover{background:var(--bad-soft)}
.btn.sm{height:28px;padding:0 9px;font-size:12px;border-radius:7px}
.btn.icon{width:28px;height:28px;padding:0;font-size:14px;color:var(--dim)}
.btn.icon:hover{color:var(--txt)}

.tag{display:inline-flex;align-items:center;gap:5px;font-size:12px;padding:1px 8px;border-radius:20px;white-space:nowrap}
/* 冷却徽标每秒跳数字：不给最小宽度，个位↔两位↔「X 分 X 秒」来回换，宽度一抖一抖的 */
.tag[data-coolleft]{min-width:92px;justify-content:center}
.tag.ok{background:var(--ok-soft);color:var(--ok)}
.tag.warn{background:var(--warn-soft);color:var(--warn)}
.tag.bad{background:var(--bad-soft);color:var(--bad)}
/* 进行中的调用：整行淡黄底，结果标签轻轻呼吸，一眼看出"还在跑" */
.logrow.live td{background:#fffdf5}
.logrow.live:hover td{background:#fff8e6}
.tag.livetag{background:var(--warn-soft);color:var(--warn);animation:livebreath 1.8s ease-in-out infinite}
@keyframes livebreath{0%,100%{opacity:1}50%{opacity:.55}}
.tag.plain{background:#f3f4f6;color:#4b5563}
.tag.brand{background:var(--brand-soft);color:var(--brand)}
/* 测速读数：没有数据就整个不占位，别让每行都留一个空盒子 */
.spd{display:inline-flex;align-items:center;font-size:11.5px;padding:1px 7px;border-radius:20px;cursor:help;
  white-space:nowrap;font-variant-numeric:tabular-nums;
  background:#f3f4f6;color:#4b5563;cursor:help}
.spd.none{display:none}
.spd.fast{background:var(--ok-soft);color:#166534}
.spd.slow{background:var(--warn-soft);color:var(--warn)}
.spd.bad{background:var(--bad-soft);color:var(--bad)}
.spd.weak{background:#f3f4f6;color:#4b5563;border:1px dashed #d1d5db}
/* 自动测速读数：跟手动读数并列，靛蓝色系 + "自动"前缀，和手动的灰/绿/红一眼分开 */
.spd.auto{background:#eef2ff;color:#4338ca}
.spd.auto.fast{background:#e0e7ff;color:#3730a3}
.spd.auto.slow{background:#fef3c7;color:#92400e}
.spd.auto.est{border:1px dashed #a5b4fc}
.chip{display:inline-block;margin:4px 6px 0 0;padding:3px 9px;border:1px solid var(--line);
  background:#fff;border-radius:6px;font-size:12px;color:#374151;cursor:pointer;max-width:100%;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:top}
.chip:hover{background:var(--brand-soft);border-color:var(--brand-line);color:var(--brand)}

.field{margin-bottom:14px}
.field:last-child{margin-bottom:0}
.field label{display:block;font-size:12.5px;color:#374151;font-weight:600;margin-bottom:5px}
.field .hint{font-size:11.5px;color:var(--dim2);margin-top:5px;line-height:1.5}
.inp{width:100%;height:36px;padding:0 10px;border:1px solid #d7dbe0;border-radius:8px;
  background:#fff;color:var(--txt);font:inherit;font-size:13.5px;transition:.12s}
.inp:focus{outline:0;border-color:var(--brand);box-shadow:0 0 0 3px rgba(79,70,229,.12)}
.inp.bad{border-color:#dc2626;box-shadow:0 0 0 3px rgba(220,38,38,.12)}
.inp.dirty-key{border-color:#d97706;box-shadow:0 0 0 3px rgba(217,119,6,.12)}
.inp::placeholder{color:#b6bcc5}
/* 系统提示词注入：多行大文本框。长段中文，比单行 .inp 高很多，resize 可拖 */
.inp.ta{height:auto;min-height:96px;padding:9px 11px;line-height:1.55;font-size:13.5px;resize:vertical}
.inp.ta.sm{min-height:72px}
.flexrow .inp.ta{flex:1;min-width:0}
select.inp{appearance:none;background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12'><path d='M2.5 4.5L6 8l3.5-3.5' fill='none' stroke='%236b7280' stroke-width='1.4' stroke-linecap='round'/></svg>");
  background-repeat:no-repeat;background-position:right 10px center;padding-right:28px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.flexrow{display:flex;gap:8px;align-items:center}
.flexrow .btn{height:36px;flex:none}
.numwrap{position:relative;flex:1}
.numwrap .inp{padding-right:40px}
.numwrap .unit{position:absolute;right:10px;top:50%;transform:translateY(-50%);
  font-size:12px;color:var(--dim2);pointer-events:none}
.prow .btn.icon{width:36px;height:36px;font-size:14px}
.cdrow{display:flex;align-items:center;gap:12px;padding:9px 0;border-bottom:1px solid var(--line2);flex-wrap:wrap}
.cdrow:last-child{border-bottom:0}
.cdrow .cdname{width:150px;font-size:12.5px;font-weight:600;line-height:1.35}
.cdrow .cdname span{display:block;font-weight:400;font-size:11px;color:var(--dim2);margin-top:2px}
.cdcell{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--dim)}
.cdcell .numwrap{width:104px;flex:none}
.cdcell .inp{width:100%;height:32px;font-size:13px;padding:0 28px 0 8px}
.cdcell .unit{right:9px;font-size:11px}
.cdsel{width:220px;flex:none}
.cdsecwrap{max-width:150px;flex:1;min-width:0}
@media (max-width:640px){
  /* 窄屏：名字独占一行，三个格子各占一列（标签在上、输入在下），
     硬塞成"标签+输入"横排会把"起始"压成两行、数字挤没 */
  .cdrow{gap:8px}
  .cdrow .cdname{width:100%}
  .cdcell{flex:1 1 0;min-width:0;flex-direction:column;align-items:stretch;
    gap:3px;white-space:nowrap;font-size:11.5px}
  .cdcell .numwrap{width:100%;flex:1 1 auto;min-width:0}
  .cdcell .inp{height:34px;padding:0 23px 0 8px}
  .cdcell .unit{right:7px;font-size:10.5px}
  /* 数字框自带的上下箭头在这么窄的格子里会把数字挤掉 */
  .cdcell .inp::-webkit-outer-spin-button,.cdcell .inp::-webkit-inner-spin-button{
    -webkit-appearance:none;margin:0}
  .cdcell .inp{-moz-appearance:textfield}
  .cdsel{width:100%;flex:1 1 100%}
  .cdsecwrap{max-width:none;flex:1 1 0}
}
.grid3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}

/* 开关 */
.sw{position:relative;display:inline-block;width:42px;height:24px;flex:none;cursor:pointer}
.sw input{position:absolute;opacity:0;width:0;height:0}
.sw i{position:absolute;inset:0;background:#d1d5db;border-radius:20px;transition:.18s}
.sw i:after{content:"";position:absolute;left:3px;top:3px;width:18px;height:18px;border-radius:50%;
  background:#fff;box-shadow:0 1px 2px rgba(0,0,0,.2);transition:.18s}
.sw input:checked + i{background:var(--brand)}
.sw input:checked + i:after{transform:translateX(18px)}
/* 键盘焦点可见：开关本身 opacity:0，Tab 走到上面没有任何提示等于盲改 */
.sw input:focus + i{box-shadow:0 0 0 3px rgba(59,130,246,.4)}
.swrow{display:flex;align-items:flex-start;gap:12px;padding:12px 0;border-bottom:1px solid var(--line2)}
.swrow:last-child{border-bottom:0}
.swrow .txt{flex:1}
.swrow .txt b{display:block;font-size:13px;font-weight:600}
.swrow .txt span{font-size:11.5px;color:var(--dim2)}

/* 分段 */
.seg{display:inline-flex;background:#f1f2f5;padding:3px;border-radius:9px;gap:2px}
.seg button{border:0;background:none;padding:5px 12px;border-radius:7px;font-size:12.5px;color:var(--dim);cursor:pointer}
.seg button.on{background:#fff;color:var(--txt);font-weight:600;box-shadow:0 1px 2px rgba(0,0,0,.08)}

/* 统计 */
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:18px}
.stat{background:#fff;border:1px solid var(--line);border-radius:12px;padding:13px 16px}
.stat b{display:block;font-size:23px;line-height:1.2;font-weight:650;letter-spacing:-.2px}
.stat span{font-size:12px;color:var(--dim)}
.stat .sub{font-size:11.5px;color:var(--dim2);margin-top:2px}

/* 成员行 */
.mem{display:flex;align-items:center;gap:10px;padding:9px 18px;border-bottom:1px solid var(--line2);flex-wrap:wrap}
.mem:last-child{border-bottom:0}
.mem:hover{background:#fafbfc}
.mem .idx{width:20px;height:20px;border-radius:50%;background:#f3f4f6;color:var(--dim);
  font-size:11px;display:flex;align-items:center;justify-content:center;flex:none}
.mem .name{font-family:ui-monospace,Consolas,monospace;font-size:12.5px;flex:1;min-width:260px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;word-break:normal}
.mem .why{font-size:11.5px;color:var(--dim2);max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
/* 删除按钮单独隔开：紧贴一排小按钮时手滑命中率高 */
.mem .ops{display:flex;gap:6px;opacity:.8;transition:.12s;flex-wrap:wrap;justify-content:flex-end;
  flex-basis:100%;margin-top:2px}   /* 永久独占第二行：「测试/测速/置顶/停用/删除」不跟状态挤一行 */
.mem .ops .op.danger-gap{margin-left:7px}
.mem:hover .ops{opacity:1}
/* 冷却徽标旁边的「取消冷却」：跟红色冷却标签一组的小按钮，不混进右侧操作排 */
.cool-clear{margin-left:6px;padding:1px 7px;font-size:11px;line-height:18px;border:1px solid #fecaca;
  border-radius:6px;background:#fff;color:#b91c1c;cursor:pointer;vertical-align:1px}
.cool-clear:hover{background:#fef2f2}
.cool-clear:disabled{opacity:.5;cursor:default}
/* 拖动排序：只有小把手能起拖。整行都能拖的话，手机上上下滑页面会误触成拖动。
   SortableJS（/_vendor/sortable.min.js）负责跟手幽灵行、避让动画、自动滚动、
   触屏指针捕获。这里只定义视觉：抓住的那行浮起来、其余行平滑滑开、原位置留虚线占位框。 */
.mem .grip{width:18px;height:22px;flex:none;display:flex;align-items:center;justify-content:center;
  color:#9aa1ab;cursor:grab;font-size:13px;letter-spacing:-2px;user-select:none;
  touch-action:none;border-radius:5px}
.mem .grip:hover{background:#eef1f5;color:#6b7280}
.mem .grip:active{cursor:grabbing}
/* 触屏：把手放大到约 36px 命中区（18px 太窄，手指对不准容易误触旁边按钮） */
@media (hover:none){
  .mem .grip{width:36px;height:34px;font-size:16px}
  .mem{padding-left:10px}
}
/* 被拖住的那行（跟手的那份）：浮起来、半透明、带阴影。SortableJS 用 dragClass
   标它（触屏 fallback 模式用 fallbackClass）。 */
.mem.drag-sort-ghost{opacity:.55;background:#fff;box-shadow:0 8px 24px rgba(0,0,0,.14);
  border-radius:10px;z-index:5}
/* 原位置留下的占位框：一眼看出松手后它会插到哪，不再靠 3px 细线猜 */
.sortable-ghost{opacity:1;background:#fafbfc;border:1.5px dashed var(--brand-line);border-radius:10px}
.sortable-ghost>*{opacity:.25}   /* 占位框里原来那行的内容压暗，只留个轮廓 */
/* 拖拽进行中：所有成员行禁掉自己的 hover 变色，免得滑过时闪来闪去 */
body.drag-sorting .mem:hover{background:inherit}
/* 逐个测试的结果列表 */
.tlist{margin:8px 0 10px;border:1px solid var(--line);border-radius:9px;overflow:hidden}
.trow{display:flex;align-items:center;gap:8px;padding:7px 12px;font-size:12.5px;
  border-bottom:1px solid var(--line2);flex-wrap:wrap}
.trow:last-child{border-bottom:0}
.trow:nth-child(odd){background:#fafbfc}
.trow .why{color:var(--dim2);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;max-width:420px}
.trow.tdim{color:var(--dim2);font-size:11.5px}

/* 模型选择下拉：自绘的，datalist 在手机上几乎没法用，而且加入一个后
   列表就"消失"了，得重新拉。这里自己画：点输入框展开，打字过滤，
   加入后焦点回去列表自动还在 */
.mwrap{position:relative;flex:1;min-width:170px;display:flex}
.mwrap .inp{width:100%}
.mdrop{position:absolute;top:calc(100% + 4px);left:0;right:0;z-index:60;background:#fff;
  border:1px solid var(--line);border-radius:9px;box-shadow:0 10px 28px rgba(15,23,42,.14);
  max-height:232px;overflow:auto}
.mdrop .mhead{padding:6px 10px;font-size:11px;color:var(--dim2);
  position:sticky;top:0;background:#fafbfc;border-bottom:1px solid var(--line2);z-index:1}
.mdrop .mi{display:flex;align-items:center;justify-content:space-between;gap:8px;
  padding:6px 10px;font-size:12.5px;cursor:pointer}
.mdrop .mi:hover,.mdrop .mi.on{background:var(--brand-soft)}
.mdrop .mi.dup .mono{color:var(--dim2)}
.mdrop .mh{padding:10px;font-size:12px;color:var(--dim2);display:flex;align-items:center;gap:8px}

/* 操作按钮用词语而不是单字："速/顶/停"这种让人猜的按钮不如多占几个字 */
.mem .ops .btn.op{height:28px;padding:0 9px;font-size:12px;background:#f3f4f6;border-radius:7px;
  color:#4b5563;border-color:transparent}
.mem .ops .btn.op:hover{background:#e5e7eb;color:#111827;border-color:transparent}
.mem .ops .btn.op:disabled{opacity:.4;background:transparent}
.mem .ops .btn.op.pinon{background:var(--brand-soft);color:var(--brand)}
/* 置顶中的「取消置顶」染成品牌色：这是"正在生效"的状态，不该跟旁边灰按钮混在一起 */

/* 停用的成员：变灰、位置留着。删掉再想加回来还得重新填模型名，停用一下更省事 */
.mem.off{background:#f7f7f9}
.mem.off .name{color:#6b7280}   /* 之前是 #9ca3af，对比度只有 2.4:1，灰得看不清 */
.mem.off .idx{opacity:.5}
.card.flash{box-shadow:0 0 0 3px rgba(220,38,38,.35);transition:box-shadow .2s}
.note.pin{background:var(--brand-soft);color:#3730a3;border-color:var(--brand-line)}
.note.pin a{color:#3730a3;font-weight:600;text-decoration:underline}

/* 空状态 */
.empty{padding:30px 18px;text-align:center;color:var(--dim2);font-size:13px}

/* 运行日志：黑底等宽，跟终端窗口一个样子。
   高度按视口算，自己内部滚动——日志一条条往里加，不能让整页跟着往下长 */
.rlog-bar{display:flex;gap:8px;align-items:center;margin:0 0 10px;flex-wrap:wrap}
.rlog-cnt{font-size:12px;color:var(--dim2)}
.rlog{background:#0d1117;color:#c9d1d9;border:1px solid #1f2937;border-radius:10px;
  padding:10px 12px;height:calc(100vh - 250px);min-height:260px;overflow-y:auto;
  font:12px/1.6 ui-monospace,SFMono-Regular,Consolas,Menlo,monospace;
  white-space:pre-wrap;word-break:break-word;user-select:text}
.rlog .rw{padding:0 2px;border-radius:3px}
.rlog .rw:hover{background:#161b22}
.rlog .lt{color:#7ee787}
.rlog .rw.plain{color:#9aa4b2}     /* 横幅/多行指引：保留自己的排版，颜色压暗一档 */
.rlog-hint{font-size:11.5px;color:var(--dim2);margin-top:8px;line-height:1.5}
@media (max-width:860px){
  .rlog{height:calc(100vh - 300px);min-height:200px}
}

/* 提示条 */
.note{display:flex;gap:9px;padding:10px 12px;border-radius:9px;font-size:12.5px;line-height:1.55;
  background:#f8f9fb;color:#4b5563;border:1px solid var(--line2)}
.note.warn{background:var(--warn-soft);color:#8a4b06;border-color:#f3dfbc}
.note.bad{background:var(--bad-soft);color:#9b1c1c;border-color:#f3cdcd}
.note b{font-weight:600}
.note span{word-break:break-word}

/* 参数行 */
.prow{display:grid;grid-template-columns:1fr 170px;gap:16px;align-items:start;
  padding:14px 0;border-bottom:1px solid var(--line2)}
.prow:last-child{border-bottom:0}
.prow .t b{display:block;font-size:13px;font-weight:600}
.prow .t span{font-size:11.5px;color:var(--dim2);display:block;margin-top:2px;line-height:1.5}

/* 表格 */
table{width:100%;border-collapse:collapse}
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
th{text-align:left;font-size:11.5px;color:var(--dim);font-weight:600;padding:7px 12px;
  background:#fafbfc;border-bottom:1px solid var(--line2);white-space:nowrap}
td{padding:8px 12px;border-bottom:1px solid var(--line2);font-size:13px;vertical-align:middle}
tr:last-child td{border-bottom:0}
/* 分页条：跟表格同宽，右边对齐。条数多时才出现（一页就装下时不占位置） */
.pager{display:flex;align-items:center;gap:8px;padding:10px 18px;
  border-top:1px solid var(--line2);flex-wrap:wrap}
.pager .dim2{font-size:11.5px;margin:0 2px}
.pager .btn.sm[disabled]{opacity:.4;cursor:default}
.pgsize{width:auto;height:28px;font-size:12px;padding:0 24px 0 8px}
/* 点得开的调用行：转过人的才有手形和悬停底色，一次过的别假装能点 */
.logrow.canopen{cursor:pointer}
.logrow.canopen:hover td{background:#f6f8fb}
.logrow.open td{background:#f6f8fb}
.logrow.open td:first-child{box-shadow:inset 3px 0 0 var(--brand)}
/* 数字列：右对齐 + 等宽 + 等宽数字，扫一列时小数点能对齐 */
th.num,td.num{text-align:right}
th.num{white-space:nowrap}
td.num{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;
  font-size:12.5px;font-variant-numeric:tabular-nums;color:var(--dim);white-space:nowrap}
/* 合计是这个请求真正的花费，比左右两列重一档 */
td.num.tot{font-weight:600;color:var(--ink)}
.attbox{padding:10px 14px 12px 20px;background:#f8fafc;border-top:1px dashed var(--line2)}
.atth{font-size:11.5px;color:var(--dim);margin-bottom:6px}
.att{display:flex;align-items:center;gap:8px;padding:3px 0;font-size:12.5px;flex-wrap:wrap}
.attn{width:16px;flex:none;text-align:right;color:var(--dim);font-size:11px}
.attm{min-width:180px;flex:none}
.attw{color:var(--dim);flex:1;min-width:120px;word-break:break-word}

/* 保存条 */
.savebar{position:fixed;left:0;right:0;bottom:0;z-index:50;display:none;align-items:center;gap:12px;
  padding:12px 26px;background:#1f2937;color:#fff;box-shadow:0 -6px 20px rgba(15,23,42,.18)}
.savebar.on{display:flex}
.savebar.on ~ #toasts{bottom:104px}
.savebar b{font-size:13px;font-weight:600}
.savebar .dotwarn{width:8px;height:8px;border-radius:50%;background:#fbbf24;flex:none}
.savebar .btn.ghost{color:#d1d5db}
.savebar .btn.ghost:hover{background:#374151;color:#fff}

/* 弹层 */
.mask{position:fixed;inset:0;z-index:80;background:rgba(17,24,39,.45);display:none;
  align-items:center;justify-content:center;padding:20px}
.mask.on{display:flex}
.dialog{background:#fff;border-radius:14px;width:420px;max-width:100%;
  box-shadow:0 24px 60px rgba(0,0,0,.25);overflow:hidden;animation:pop .14s ease-out}
@keyframes pop{from{transform:scale(.97);opacity:0}to{transform:scale(1);opacity:1}}
.dialog .dh{padding:16px 20px 6px;font-size:15px;font-weight:650}
.dhint{display:none;color:#b91c1c;font-size:12px;margin-top:7px;line-height:1.5}
.dialog .db{padding:6px 20px 16px}
.dialog .df{padding:12px 20px;background:#fafbfc;border-top:1px solid var(--line2);
  display:flex;justify-content:flex-end;gap:8px;align-items:center}
/* 成员历史弹层：比默认弹窗宽，内容按时间倒序、可分页 */
.dialog.wide{width:760px;max-width:96vw}
.dialog.wide .db{padding:0 0 4px;max-height:70vh;overflow:auto}
.dialog.wide .mhist-bar{display:flex;align-items:center;gap:10px;padding:12px 18px 8px;flex-wrap:wrap}
.dialog.wide .mhist-hint{font-size:12px;color:var(--dim);line-height:1.5;flex:1;min-width:160px}
.mhist-foot{padding:10px 18px;background:#fafbfc;border-top:1px solid var(--line2);
  display:flex;align-items:center;gap:10px;flex-wrap:wrap}
/* 原始回复弹层（Item 517）：宽容器 + 暗色代码面板。
   浅色弹层体配终端式暗色代码区：暗底用低饱和暗蓝灰（不用纯黑），
   靠亮度差 + 1px 顶边高光跟弹层体分层，长文本跟页面配色不打架。
   Item 519 起长行容器内自动换行（pre-wrap + overflow-wrap），不横向拖 */
.dialog.rawdlg{width:880px;max-width:96vw}
.dialog.rawdlg .db{padding:0 0 4px;max-height:74vh;overflow:auto}
.rawwrap{padding:12px 18px 16px;display:flex;flex-direction:column;gap:14px}
.rawseg-h{display:flex;align-items:baseline;gap:8px;font-size:12px;color:var(--dim);margin-bottom:6px;flex-wrap:wrap}
.rawpre{background:#1c232b;color:#d9e1ea;border:1px solid #2b3540;border-top-color:#3d4a57;
  border-radius:10px;padding:12px 14px;margin:0;max-height:52vh;overflow:auto;
  font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;
  font-size:13px;line-height:1.55;white-space:pre-wrap;overflow-wrap:anywhere;
  word-break:break-word;tab-size:4}
.rawnote{font-size:12px;color:var(--dim2);line-height:1.5}
/* Item 519：拼装视图的块标注。思考/正文/工具调用各用一种标签头，
   左侧 3px 色条区分通道；暗底上拉亮度差，跟代码面板不打架 */
.rawblk{margin:0 0 12px}
.rawblk-h{margin-bottom:5px}
.rawblk-tag{display:inline-block;font-size:11.5px;font-weight:600;line-height:1.5;
  padding:1px 9px;border-radius:20px;border:1px solid transparent}
.rawblk.think .rawblk-tag{color:#c4b5fd;border-color:#4c4470;background:#27233d}
.rawblk.body .rawblk-tag{color:#7dd3fc;border-color:#2e566b;background:#1c2f3d}
.rawblk.tool .rawblk-tag{color:#fcd34d;border-color:#6b5324;background:#332a10}
.rawblk.think .rawpre{border-left:3px solid #7c6bd1}
.rawblk.body .rawpre{border-left:3px solid #38bdf8}
.rawblk.tool .rawpre{border-left:3px solid #d97706}
.rawtool-h{font-size:12px;color:#e2c88a;margin:8px 0 4px}
/* 关键标识带：finish_reason / usage / [DONE] 全在这条带里，不剔除 */
.rawmeta{font-size:12px;color:#9fb0c0;line-height:1.8;background:#202934;
  border:1px solid #2b3540;border-radius:8px;padding:7px 11px;margin:0 0 12px;
  overflow-wrap:anywhere;word-break:break-word}
.rawmeta-sep{color:#4b5866;margin:0 7px}
/* 兜底区：没拼进上文的原始行默认收起，点开原样看，一行不丢 */
details.rawother{margin:0 0 6px}
details.rawother>summary{cursor:pointer;font-size:12px;color:var(--dim2);user-select:none}
details.rawother>summary:hover{color:var(--dim)}
details.rawother[open]>summary{margin-bottom:6px}
/* 键盘焦点环：≥2px、浅底深底都看得清（可达性硬要求） */
.btn:focus-visible{outline:2px solid var(--brand);outline-offset:1px}
.rawpre:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
.mem .name{cursor:pointer}
.mem .name:hover{text-decoration:underline;color:var(--brand)}
/* 会话格：emoji 当会话的脸，短号小字跟在后面 */
.sesslink{color:#2563eb;text-decoration:none;font-variant-numeric:tabular-nums;
  display:inline-flex;align-items:center;gap:5px}
.sesslink:hover .sesscode{text-decoration:underline;color:var(--brand)}
.semoji{font-size:16px;line-height:1}
.sesscode{font-size:11.5px}
td.nowrap{white-space:nowrap}

/* ---------- Item 457 v3 结构件：分段卡 / 状态胶囊 / 常驻加入区 / 行内设置 ---------- */
.segbar{display:flex;align-items:center;gap:12px;padding:9px 18px;background:#fbfbfd;
  border-bottom:1px solid var(--line2);flex-wrap:wrap}
.segbar .seg-hint{font-size:11.5px;color:var(--dim2);margin-left:auto}
.segbar .seg button .cnt{font-size:11px;background:#e5e7eb;color:#4b5563;border-radius:20px;
  padding:0 6px;line-height:16px}
.segbar .seg button.on .cnt{background:var(--brand-soft,#eef2ff);color:var(--brand)}
.segpane{display:none}
.segpane.on{display:block}
.segpane>.pad{padding:16px 18px}
.expstat{display:inline-flex;align-items:center;gap:7px;padding:3px 11px;border-radius:20px;
  border:1px solid var(--line);background:#fafbfc;font-size:12px;color:var(--dim);cursor:pointer;user-select:none}
.expstat:hover{border-color:var(--brand-line,#c7d2fe);background:var(--brand-soft,#eef2ff);color:var(--brand)}
.expstat .dot{width:7px;height:7px;border-radius:50%;background:var(--ok,#16a34a);flex:none}
.expstat.off{border-color:#f3dfbc;background:var(--warn-soft,#fffbeb);color:#8a4b06}
.expstat.off .dot{background:var(--warn,#d97706)}
.flashrow{box-shadow:0 0 0 2px var(--brand-line,#c7d2fe)}
.more{position:relative}
.more .menu{position:absolute;right:0;top:calc(100% + 6px);z-index:70;min-width:170px;background:#fff;
  border:1px solid var(--line);border-radius:10px;box-shadow:0 10px 28px rgba(0,0,0,.12);padding:5px;display:none}
.more.open .menu{display:block}
.more .menu button{display:flex;width:100%;align-items:center;gap:8px;border:0;background:none;text-align:left;
  padding:7px 10px;border-radius:7px;font-size:12.5px;color:#374151;cursor:pointer}
.more .menu button:hover{background:#f3f4f6}
.more .menu button.danger{color:var(--bad,#dc2626)}
.more .menu button.danger:hover{background:var(--bad-soft,#fef2f2)}
.more .menu hr{border:0;border-top:1px solid var(--line2);margin:5px 0}
.btn.icon{width:34px;padding:0;font-size:15px}
.addzone{padding:14px 18px;background:#fafbfc;border-top:1px solid var(--line2);display:grid;grid-template-columns:3fr 2fr;gap:22px;align-items:start}
.addblock{min-width:0}
.addtitle{font-size:12.5px;font-weight:650;color:#374151;margin-bottom:6px}
.addtitle .sub{font-weight:400;color:var(--dim2);font-size:11.5px;margin-left:4px}
.sumstrip{display:flex;border:1px solid var(--line2);border-radius:10px;overflow:hidden;background:#fbfbfd;flex-wrap:wrap}
.sumstrip .cell{flex:1;min-width:120px;padding:10px 14px;border-right:1px solid var(--line2)}
.sumstrip .cell:last-child{border-right:0}
.sumstrip .cell b{display:block;font-size:15px;font-weight:650}
.sumstrip .cell span{font-size:11.5px;color:var(--dim2)}
.memdet{display:none;flex:1 1 100%;order:4;border-top:1px dashed var(--line2);margin-top:8px;padding:10px 0 2px}
.memdet.on{display:block}
.memdet .grid2{gap:12px}
.memdet .note{margin:0;padding:10px 14px;font-size:11.5px;line-height:1.6}
.mdrop .mi .meta{font-size:11px;color:var(--dim2);white-space:nowrap;flex:none}
.mdrop .mi>span:first-child{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mdrop .mi.taken{opacity:.55;cursor:not-allowed}
.mdrop .mi.taken:hover{background:none}
.rlog-lv{width:112px;flex:none}
.radios{display:flex;flex-direction:column;gap:2px}
.rrow{display:flex;align-items:center;gap:9px;padding:7px 10px;border-radius:8px;font-size:13px;cursor:pointer}
.rrow:hover{background:#f8fafc}
.rrow input{accent-color:var(--brand);width:15px;height:15px}
.aliasrow{display:flex;align-items:center;gap:10px;padding:9px 18px;border-bottom:1px solid var(--line2);flex-wrap:wrap}
.aliasrow:last-child{border-bottom:0}
.aliasrow .ln{width:40%;min-width:150px}
.aliasrow .gn{flex:1;min-width:130px}
.aliasrow .ops{display:flex;gap:6px;justify-content:flex-end}
.searchbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
@media(max-width:900px){
  .segbar{padding:8px 14px;gap:8px}
  .segbar .seg{width:100%}
  .segbar .seg button{flex:1;justify-content:center;padding:6px;font-size:12px}
  .segbar .seg-hint{margin-left:0;width:100%;font-size:11px}
  .addzone{padding:12px 14px;gap:14px;grid-template-columns:1fr}
  .addblock{grid-column:1/-1}
  .sumstrip .cell{min-width:45%}
  .memdet .grid2{grid-template-columns:1fr}
  .aliasrow .ln,.aliasrow .gn{width:100%;min-width:0}
}
@media(max-width:420px){
  .segbar .seg button .cnt{display:none}
  .expstat{font-size:11.5px;padding:3px 9px}
}
/* toast */
#toasts{position:fixed;right:22px;bottom:84px;z-index:90;display:flex;flex-direction:column;gap:8px;align-items:flex-end}
.toast{background:#1f2937;color:#fff;padding:9px 14px;border-radius:9px;font-size:12.5px;
  max-width:420px;box-shadow:0 8px 24px rgba(0,0,0,.2);animation:pop .16s ease-out;line-height:1.5;
  overflow-wrap:anywhere}
.toast.ok{background:#166534}
.toast.bad{background:#991b1b}
.toast.warn{background:#92400e}
.toast .tact{margin-left:10px;background:#fff;color:#111827;border:0;border-radius:6px;
  padding:3px 9px;font-size:12px;font-weight:600;cursor:pointer}
.toast .tact:hover{background:#e5e7eb}

/* 错误面板 */
.errbox{background:var(--bad-soft);border:1px solid #f3cdcd;color:#9b1c1c;border-radius:11px;
  padding:12px 16px;margin-bottom:14px;font-size:12.5px}
/* 错误详情：等宽、可滚动、点一下全选——复制给 AI 诊断用 */
.dlgpre{background:#f8fafc;border:1px solid var(--line);border-radius:9px;padding:10px 12px;
  max-height:300px;overflow:auto;font-family:ui-monospace,Consolas,monospace;font-size:12px;
  line-height:1.55;white-space:pre-wrap;word-break:break-all;margin:0 0 4px;color:#111827;
  user-select:all;cursor:text}
.errbox b{display:block;margin-bottom:4px;font-size:13px}
.errbox ul{margin:0;padding-left:18px}
.errbox li{margin:2px 0}

@media(max-width:860px){
  .hs{display:none}
  /* 窄屏放不下 9 列：输入/输出先收起来，「合计」留着——一屏能看出一回花了多少 */
  .tokio{display:none}
  .tw table{min-width:500px}
  .tw{position:relative}
  .tw:after{content:"";position:absolute;top:0;right:0;bottom:0;width:22px;
    background:linear-gradient(to right,rgba(255,255,255,0),#fff);pointer-events:none}
  .mem .why{display:none}
  .app{flex-direction:column}
  .side{width:auto;height:auto;position:sticky;top:0;z-index:30;border-right:0;border-bottom:1px solid var(--line);
    padding:10px 12px;flex-direction:row;align-items:center;gap:10px;overflow-x:auto}
  .brand{padding:0 8px 0 0;flex:none}
  .brand small{display:none}
  .nav{flex-direction:row;gap:4px}
  .nav button{white-space:nowrap;padding:6px 10px}
  .nav .ico{display:none}
  .sidefoot{display:none}
  .wrap{padding:16px 14px 130px}
  .topbar{padding:12px 14px}
  .stats{grid-template-columns:1fr 1fr}
  .grid2,.grid3{grid-template-columns:1fr}
  .prow{grid-template-columns:1fr;gap:8px}
  .savebar{padding:10px 14px;gap:8px}
  .savebar b{font-size:12px}
}
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <div class="brand">
      <div class="mark">R</div>
      <div><b>路由组</b><small>坏了自动换下一个</small></div>
    </div>
    <nav class="nav" id="nav">
      <button data-act="tab" data-tab="chains" class="on"><span class="ico">⇄</span>路由组</button>
      <button data-act="tab" data-tab="providers"><span class="ico">☁</span>供应商</button>
      <button data-act="tab" data-tab="aliases"><span class="ico">⌁</span>别名与默认</button>
      <button data-act="tab" data-tab="settings"><span class="ico">⚙</span>运行参数</button>
      <button data-act="tab" data-tab="rawlog"><span class="ico">▤</span>运行日志</button>
      <button data-act="tab" data-tab="data"><span class="ico">⇩</span>数据与备份</button>
    </nav>
    <div class="sidefoot"><span class="dot" id="livedot"></span><span id="sideaddr">127.0.0.1</span></div>
  </aside>
  <main class="main">
    <div class="topbar">
      <div>
        <h1 id="ttl">路由组</h1>
        <p id="sub">正在加载…</p>
      </div>
      <div class="grow"></div>
      <span id="livetime" class="dim2" style="font-size:11.5px"></span>
      <span class="tag plain" id="uptimeTag" style="display:none" title=""></span>
      <button class="btn ghost sm" id="errbtn" data-act="show-err" style="display:none;color:#9b1c1c;border-color:#f3cdcd" title="最近一次报错的完整信息，可以全文复制给别的 AI 诊断">上次错误</button>
    </div>
    <div class="wrap" id="view"></div>
    <nav class="outline" id="outline" title="本页目录：点一下跳到对应卡片；滚到哪亮到哪"></nav>
  </main>
</div>

<div class="savebar" id="savebar">
  <span class="dotwarn"></span><b id="savetext">有未保存的改动</b>
  <span class="grow"></span>
  <button class="btn ghost" data-act="discard">放弃</button>
  <button class="btn primary" data-act="save">保存并生效</button>
</div>

<script src="/_vendor/sortable.min.js"></script>

<div class="mask" id="mask"></div>
<div id="toasts" aria-live="polite"></div>

<script>
"use strict";
var S = {tab:"chains", cfg:null, state:null, dirty:false, errors:[], models:{}, lastTest:{},
         lastProv:{}, busy:false, savedAt:0, lastErr:null,
         advOpen:false,   /* 设置页「高级」面板展开着没有。原生 details 的状态只活在
                             DOM 上，而 5 秒轮询会把 #view 整个重建——不托在这里，
                             用户一读就看着它自己收回去 */
         logOpenCard:false,   /* 路由组页「最近调用」整块卡片展开着没有，同理要托管 */
         /* 设置页「高级」面板里的二级折叠块，各自记展开状态（回弹根因：5 秒轮询重建 DOM，
            原生 details 的 open 只活在被丢掉的那份 DOM 上，不托管就一展开自己收回） */
         injOpen:false,   /* 系统提示词注入 */
         cdOpen:false,    /* 各种失败分别歇多久 */
         cd2Open:false,   /* 单独给某个模型设冷却 */
         logPage:1, logSize:50, logOpen:{},
         /* Item 457 v3：组卡片分段、成员行「这格设置」、过滤词、出厂值对照 —— 同 advOpen，
            5 秒轮询重建 #view，状态只活在 DOM 上就会被冲掉，统一托管在这里 */
         gseg:{},      /* {组名: "basic"|"members"}，缺省 = "members" */
         setseg:"cc",  /* 设置页「按模型单独调（批量）」的分段：cc 并发 / tm 耐心 / cd 冷却 */
         memdet:{},    /* {"组名|成员pid": true}，成员行「这格设置」展开着没有 */
         aliasQ:"", provQ:"", logQ:"", logLv:"", logFail:false,
         baseCfg:null  /* 上次落盘的配置副本：算「未保存的改动 N 处」 */,
         settle:0,   /* 拖动松手后的一小段静默期（时间戳），让落位动画走完再重绘 */
         stateOk:true}; /* 最近一次 /_state 是否成功。决定 livedot 该绿还是红 */

function $(s){ return document.querySelector(s); }
function esc(s){
  return String(s==null?"":s).replace(/[&<>"']/g, function(c){
    return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
  });
}
function P(){ return 'data-path="' + esc(JSON.stringify([].slice.call(arguments))) + '"'; }
function clone(o){ return JSON.parse(JSON.stringify(o)); }
function num(v,d){ var n=Number(v); return isFinite(n)?n:d; }

/* ================= 数据层（借鉴 SWR / React Query 的成熟模式） =================
   三级分工：

   Store    —— 缓存底座。key → {data, etag, inflight, at}。
   req      —— 取数。同 key 在途请求合并成一个；带 ETag 走 304 省流量；
               用「代际号」丢弃过期响应（用户改了配置后，路上那份旧的就不许落地）。
   Scheduler—— 什么时候取。可见性感知、指数退避、忙时让路（见文件末尾 Sched）。
   Zones    —— 数据怎么落到页面。按分区增量更新，不再整页 innerHTML。 */

var Store = {
  cache: {},      // key → {data, etag, inflight, at}
  gen: 0,         // 全局代际号：用户改配置（touch）时 +1，路上的旧响应作废
  get: function(k){ var e=this.cache[k]; return e?e.data:null; },
  put: function(k, data, etag){
    var e=this.cache[k]||(this.cache[k]={});
    e.data=data; e.etag=etag||null; e.at=Date.now();
  }
};

/* 取数。参数：
   key     缓存键（一般是 URL 本身）
   url     请求地址
   opts    { guard }  guard=true 时请求发出后 Store.gen 变了，响应直接丢弃
   返回 Promise<data>；304 时用缓存数据 resolve（引用不变，调用方据此判断"没变"） */
var STALE={};   // 哨兵：这批数据在路上时用户动过手，整批作废，调用方直接跳过这一轮
function req(key, url, opts){
  opts=opts||{};
  var e=Store.cache[key]||(Store.cache[key]={});
  // guard 语义不同的请求不能共用在途 Promise：轮询的可以被作废，
  // 但用户点「放弃改动」主动发起的读取不能跟着被当成过期丢掉（反之亦然）
  var slot=opts.guard?"ginflight":"inflight";
  if(e[slot]) return e[slot];                     // 在途合并：同 key 同语义并发只发一个
  var gen=Store.gen;
  var headers={};
  if(e.etag) headers["If-None-Match"]=e.etag;
  // 超时兜底：一次请求如果永远不回来（服务端线程卡住、连接半开），
  // 不加这道闸的话在途槽永远不清、调度的 running 也永不复位，页面就再也不更新了
  var ctl=(typeof AbortController!=="undefined")?new AbortController():null;
  var timer=ctl?setTimeout(function(){ try{ ctl.abort(); }catch(_){} }, 12000):null;
  var p=fetch(url,{cache:"no-store",headers:headers,signal:ctl?ctl.signal:undefined}).then(function(r){
    // 代际检查放最前：不论 304 还是 200，请求发出后用户动过手，这批数据就是过期的。
    // 以前只在 200 的 json 回调里查代际，304 分支直接复用旧对象——等于给过期数据开后门，
    // 轮询回来会把用户正改的东西顶掉，保存条也跟着消失。
    if(opts.guard && gen!==Store.gen) return STALE;
    if(r.status===304) return e.data;             // 没变：省掉整包 JSON，直接复用缓存
    return r.json().then(function(d){
      Store.put(key, d, r.headers.get("ETag"));
      return d;
    });
  }).finally(function(){ if(timer) clearTimeout(timer); e[slot]=null; });
  e[slot]=p;
  return p;
}

/* ================= 分区渲染 =================
   每个 zone 是页面上一块可以独立更新的区域：
     sel     挂载点选择器
     render  参数 → HTML 字符串（innerHTML 替换）
   组卡片这类"一组一块"的区域用工厂现造（前缀:组名）。
   两条护栏：
     ① 焦点保护：用户正在这块里打字（INPUT/TEXTAREA/SELECT/contenteditable），
        这一次先不动它——重建会吞掉未提交的输入；
     ② 同串去重：生成的 HTML 和上次写进去的一模一样就跳过，DOM 一个字节不碰（不闪）。 */
var Zones={
  defs:{},   // id → {sel, render}
  facs:{},   // 前缀 → function(arg) → {sel, render}（动态区工厂）
  html:{},   // id → 上次写入的 HTML（去重用）
  reg:function(id, sel, render){ this.defs[id]={sel:sel, render:render}; },
  fac:function(prefix, make){ this.facs[prefix]=make; },
  update:function(id, arg){
    var d=this.defs[id];
    if(!d){
      var i=id.indexOf(":");
      if(i<0 || !this.facs[id.slice(0,i)]) return false;
      d=this.defs[id]=this.facs[id.slice(0,i)](id.slice(i+1));
    }
    var el=document.querySelector(d.sel);
    if(!el) return false;                       // 挂载点不在（页签没开）：等整页渲染补上
    var ae=document.activeElement;
    if(ae && el.contains(ae) &&
       (/^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName) || ae.isContentEditable)) return false;
    var h;
    try{ h=d.render(arg); }catch(err){ console.error("zone "+id, err); return false; }
    if(this.html[id]===h) return false;
    el.innerHTML=h; this.html[id]=h;
    return true;
  }
};

/* 静态区：页签里的固定块 */
Zones.reg("stats",  '[data-zone="stats"]',  function(){ return statsHtml(); });
Zones.reg("pins",   '[data-zone="pins"]',   function(){ return pinsHtml(); });
Zones.reg("logcard",'[data-zone="logcard"]',function(){ return logCardHtml(); });
Zones.reg("ccauto", '[data-zone="ccauto"]', function(){ return ccAutoHtml(); });
Zones.reg("porthint",'[data-zone="porthint"]',function(){ return portHintHtml(); });
Zones.reg("dstat",  '[data-zone="dstat"]',  function(){ return dataStateTableHtml(); });
/* 组卡片里的两块：成员行（健康/速度/置顶徽标）与测速结果盒 */
Zones.fac("gmem", function(g){
  return {sel:'[data-grpcard="'+CSS.escape(g)+'"] .card-b', render:function(hm){ return chainRowsHtml(g, hm); }};
});
Zones.fac("gtest", function(g){
  return {sel:'[data-tres="'+CSS.escape(g)+'"]', render:function(){ return testBox(g); }};
});

/* 页面正文里有没有被选中的文字：有的话重写 DOM 会把选区打掉，
   用户刚要复制的一段就没了。忙分支里也要拿它挡一道 */
function selInView(){
  if(!window.getSelection) return false;
  var s=window.getSelection();
  if(!String(s)) return false;
  var a=s.anchorNode, v=document.getElementById("view");
  return !!(a && v && (a===v || v.contains(a)));
}
/* 忙时让路：与旧 busyNow 语义一致。分区渲染后大部分场景输入框不再被重建，
   但拖拽中、选区中、弹窗开着的重绘仍要避开——只刷数据不碰 DOM。 */
function busyNow(){
  if(S.dirty) return true;
  if(S.busy) return true;   // 测速进行中：别处重建行会把「测中…」冲掉
  var typing=document.activeElement &&
    /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if(document.querySelector("#mask.on")) return true;
  if(typing) return true;
  if(selInView()) return true;
  if(document.querySelector("input[data-unlock]:not([readonly]), input[data-unlock]:not([data-mask])")) return true;
  if(dragHold()) return true;
  return !!S.settle && Date.now()<S.settle;
}
function dur(s){
  s=Math.max(0,Math.floor(s||0));
  if(s<60) return s+" 秒";
  if(s<3600) return Math.floor(s/60)+" 分钟";
  var h=Math.floor(s/3600), m=Math.floor((s%3600)/60);
  return h+" 小时"+(m?" "+m+" 分":"");
}
/* 服务已经跑了多久：服务端只给「从哪一刻开始」（绝对时间戳），这里现算。
   不能要"已经跑了多少秒"——那字段每秒都变，会让 ETag 永不命中（304 白算），
   而且 304 复用旧包时秒数就冻住了，「已运行」看着停走 */
function uptimeOf(d){
  if(!d) return 0;
  if(d.started_at) return Math.max(0, Math.floor(Date.now()/1000 - d.started_at));
  return Math.max(0, Math.floor(d.uptime||0));   // 旧版服务端只给 uptime，兜底
}
function toast(msg, kind, action, ms, full){
  var box=$("#toasts");
  // 带撤销按钮的吐司不许被后来者挤掉——那是你反悔的唯一入口。
  // 只挤掉没撤销按钮的那条；全都是撤销吐司时宁可多留一条也不删
  while(box.children.length>=3){
    var victim=null;
    for(var ci=0;ci<box.children.length;ci++){
      if(!box.children[ci].dataset.undo){ victim=box.children[ci]; break; }
    }
    if(!victim) break;
    victim.remove();
  }
  // 报错都记下来：吐司几秒就没了，之后还能从顶栏「上次错误」翻出全文复制
  if(kind==="bad"){
    S.lastErr={text:String(msg), full:String(full||msg), at:Date.now()};
    renderErrBtn();
  }
  var el=document.createElement("div");
  el.className="toast "+(kind||"");
  var t=document.createElement("span"); t.textContent=msg; el.appendChild(t);
  if(kind==="bad" && full && String(full)!==String(msg)){
    var db=document.createElement("button");
    db.className="tact"; db.textContent="详情";
    db.title="看完整错误信息，可以全文复制";
    db.onclick=function(){ el.remove(); showErrBox(); };
    el.appendChild(db);
  }
  if(action){
    var btn=document.createElement("button");
    btn.className="tact"; btn.textContent=action.label;
    btn.onclick=function(){ action.fn(); el.remove(); };
    el.appendChild(btn);
    el.dataset.undo="1";
  }
  box.appendChild(el);
  setTimeout(function(){ el.style.transition="opacity .25s"; el.style.opacity="0";
    setTimeout(function(){ el.remove(); },260); },
    ms || (kind==="bad" ? 8000 : (action ? 15000 : 3600)));
}

/* 报错详情弹窗：全文展示 + 一键复制，方便把错误原样贴给别的 AI 帮忙诊断 */
function showErrBox(){
  var e=S.lastErr;
  if(!e) return;
  S.lastErrSeen=Date.now(); renderErrBtn();   // 看过了，「新错误」的提示就撤掉
  dialog({
    title:"最近一次错误（"+new Date(e.at).toLocaleTimeString()+"）",
    pre:e.full, ok:"关闭", extra:"知道了，清除"
  }).then(function(v){
    if(v==="extra"){ S.lastErr=null; renderErrBtn(); }
  });
}
function renderErrBtn(){
  var el=$("#errbtn");
  if(!el) return;
  el.style.display = S.lastErr ? "" : "none";
  // 刚发生的错误标成「新错误」高亮，跟一小时前的旧账区分开
  var fresh = S.lastErr && S.lastErr.at > (S.lastErrSeen||0);
  el.textContent = fresh ? "新错误" : "上次错误";
  el.style.background = fresh ? "#fee2e2" : "";
  el.style.fontWeight = fresh ? "700" : "";
}

function clearToasts(kind){
  var box=$("#toasts"); if(!box) return;
  [].slice.call(box.children).forEach(function(el){
    if(!kind || el.classList.contains(kind)) el.remove();
  });
}

/* ---------------- 弹层 ---------------- */
function dialog(opts){
  return new Promise(function(resolve){
    var m=$("#mask");
    var back=document.activeElement;      // Esc/确定之后把焦点还给点开它的那个按钮
    m.innerHTML =
      '<div class="dialog" role="dialog" aria-modal="true" aria-labelledby="dlgttl">'+
        '<div class="dh" id="dlgttl">'+esc(opts.title)+'</div>'+
        '<div class="db">'+
          (opts.text?'<div style="font-size:13px;color:#4b5563;line-height:1.6;margin-bottom:12px">'+esc(opts.text)+'</div>':'')+
          (opts.pre?'<pre class="dlgpre">'+esc(opts.pre)+'</pre>':'')+
          (opts.input!==undefined?'<input class="inp" id="dlginput" inputmode="numeric" aria-label="'+esc(opts.title)+'" value="'+esc(opts.input||"")+'" placeholder="'+esc(opts.placeholder||"")+'">':'')+
          '<div id="dlgerr" class="dhint"></div>'+
        '</div>'+
        '<div class="df">'+
          '<button class="btn ghost" data-dlg="0">取消</button>'+
          (opts.pre?'<button class="btn" data-act="copy" data-text="'+esc(opts.pre)+'" title="把完整错误原文复制到剪贴板">复制全文</button>':'')+
          (opts.extra?'<button class="btn" data-dlg="2">'+esc(opts.extra)+'</button>':'')+
          '<button class="btn '+(opts.danger?"danger":"primary")+'" data-dlg="1">'+esc(opts.ok||"确定")+'</button>'+
        '</div>'+
      '</div>';
    m.classList.add("on");
    var opened=Date.now();
    var inp=$("#dlginput"), err=$("#dlgerr");
    if(inp){ inp.focus(); inp.select(); }
    else{ var fb=m.querySelector(".df .btn.primary,.df .btn");
          if(fb && fb.focus) fb.focus(); }   // 没输入框就把焦点放进弹窗，Tab 才圈得住
    function bad(msg){
      if(err){ err.textContent=msg; err.style.display="block"; }
      if(inp){ inp.classList.add("bad"); inp.focus(); }
      return false;
    }
    function tryOk(){
      var val = inp ? inp.value.trim() : true;
      if(opts.validate){
        var msg=opts.validate(val);
        if(msg) return bad(msg);
      }
      close(val);
    }
    function close(val){
      m.classList.remove("on"); m.innerHTML="";
      document.removeEventListener("keydown", key);
      if(back && back.focus) { try{ back.focus(); }catch(_){} }
      resolve(val);
    }
    function key(ev){
      if(ev.key==="Escape"){ ev.preventDefault(); close(null); return; }
      if(ev.key==="Enter" && ev.target.tagName==="INPUT"){ ev.preventDefault(); tryOk(); return; }
      // 焦点锁在弹窗里：以前 Tab 能跑到背景上，把页签都切走，弹窗还挂着
      if(ev.key==="Tab"){
        var f=[].slice.call(m.querySelectorAll("button, input")).filter(function(x){
          return !x.disabled && x.offsetParent!==null;
        });
        if(!f.length) return;
        var i=f.indexOf(document.activeElement);
        ev.preventDefault();
        var n = ev.shiftKey ? (i<=0 ? f.length-1 : i-1) : (i===f.length-1 || i<0 ? 0 : i+1);
        f[n].focus();
      }
    }
    document.addEventListener("keydown", key);
    m.onclick=function(ev){
      var b=ev.target.closest("[data-dlg]");
      if(b){
        var k=b.dataset.dlg;
        if(k==="1"){ tryOk(); return; }
        close(k==="2" ? "extra" : null);
        return;
      }
      // 双击"顶"时第二下正好落在刚出现的遮罩上，会把弹窗直接关掉。
      // 打开后的前 250ms 忽略遮罩点击。
      if(ev.target===m && Date.now()-opened>250){ close(null); }
    };
    if(inp){ inp.addEventListener("input", function(){ inp.classList.remove("bad"); if(err) err.style.display="none"; }); }
  });
}
function ask(title, text, value, placeholder){
  return dialog({title:title, text:text, input:value===undefined?"":value, placeholder:placeholder});
}
function confirmBox(title, text, ok, danger){
  return dialog({title:title, text:text, ok:ok||"确定", danger:danger});
}

/* ---------------- 数据读写 ---------------- */
function getPath(obj, path){
  var o=obj;
  for(var i=0;i<path.length;i++){ if(o==null) return undefined; o=o[path[i]]; }
  return o;
}
function setPath(obj, path, val){
  var o=obj;
  for(var i=0;i<path.length-1;i++){
    if(o[path[i]]==null || typeof o[path[i]]!=="object") o[path[i]]={};
    o=o[path[i]];
  }
  o[path[path.length-1]]=val;
}
/* 停用是"按组"的：同一个成员在 A 组停了，B 组还可以用。 */
function offOf(g){
  var d=(S.cfg&&S.cfg.disabled)||{};
  if(Array.isArray(d)) return d;          // 兼容老页面缓存的全局数组
  return d[g]||[];
}
/* ---------------- 成员身份证 <-> 显示名 ----------------
   成员串（chains 里的 "前缀/模型"）现在前缀是供应商的内部 pid（p_xxxxxxxx），
   人看不懂也不该看到。所有"给人看"的地方用 dispName() 翻成「供应商名字/模型」；
   数据里存的、回传给后端的，一律用 pid 串（后端两个都认，但 pid 才是稳定的）。 */
function pidNames(){
  return (S.meta && S.meta.config && S.meta.config.pid_names) || {};
}
function dispName(member){
  if(!member) return "";
  var s=String(member), i=s.indexOf("/");
  if(i<0) return s;
  var pre=s.slice(0,i), nm=pidNames()[pre];
  return (nm?nm:pre)+s.slice(i);
}
/* 反过来：页面里拼出来的「供应商名字/模型」-> pid 串。认不出就原样返回，
   交给后端再试一次（后端对显示名也有兜底解析）。 */
function pidOf(member){
  if(!member) return "";
  var s=String(member), i=s.indexOf("/");
  if(i<0) return s;
  var pre=s.slice(0,i), pn=pidNames();
  if(pn[pre]) return s;                          // 本来就是 pid
  var hit="";
  Object.keys(pn).forEach(function(pid){ if(pn[pid]===pre) hit=pid; });
  return (hit||pre)+s.slice(i);
}
/* 只更新置顶相关的那几小块，不动整页 —— 免得打断正在填的输入框。
   （以前路由组页整页只在进入时渲染一次，置顶到期后一直显示"剩 59 秒"。） */
function refreshPins(){
  var pins=(S.state&&S.state.pins)||{};
  [].forEach.call(document.querySelectorAll("[data-pinrow]"), function(row){
    var g=row.dataset.group, m=row.dataset.member;
    // 置顶表里的 member 是显示名（后端翻过），行上的 data-member 是 pid 串
    var p=(pins[g]&&pins[g].member===dispName(m))?pins[g]:null;
    var tag=row.querySelector(".ptag");
    if(tag){
      var txt="";
      if(p){
        txt="置顶 · 剩 "+dur(p.left)+(p.active===false?"（未生效）":"");
      }
      if(tag.textContent!==txt){
        tag.textContent=txt;
        tag.title=p?(p.active===false?(p.why||"已失效"):"只影响新的请求，不动配置里的顺序"):"";
      }
      if(tag.style.display!==(p?"":"none")) tag.style.display=p?"":"none";
    }
    var btn=row.querySelector(".pbtn");
    if(btn && !btn.disabled && btn.textContent!==(p?"取消置顶":"置顶")){
      btn.textContent=p?"取消置顶":"置顶";
      btn.classList.toggle("pinon", !!p);
      btn.setAttribute("aria-label",(p?"取消置顶 ":"置顶 ")+dispName(m));
      btn.title=p?"取消置顶：恢复配置里原来的顺序"
                 :"临时置顶：接下来的一段时间，新请求都会先试它，到点自动恢复。只影响请求顺序，不改配置";
    }
  });
}
function touch(){
  Store.gen++;   // 发出的拉配置请求回来时，看代际号变了没有——变了说明数据已经过期
  if(!S.dirty){ S.dirty=true; $("#savebar").classList.add("on"); }
  var st=$("#savetext"); if(st) st.textContent="有未保存的改动 · "+dirtyCount()+" 处";
  syncTestButtons();
}
function cleanDirty(){
  S.dirty=false; $("#savebar").classList.remove("on");
}

/* 侧栏地址、数据更新时刻、服务启动时间：纯文字，忙时也可以安全更新 */
function headerPatch(d){
  $("#sideaddr").textContent="127.0.0.1:"+d.port;
  var el=$("#livetime"), now=new Date();
  if(el) el.textContent="数据更新于 "+
    ("0"+now.getHours()).slice(-2)+":"+("0"+now.getMinutes()).slice(-2)+":"+("0"+now.getSeconds()).slice(-2);
  // 服务启动时间：一眼看出现在跑的是新程序还是改代码前的旧进程
  var ut=$("#uptimeTag"), up=uptimeOf(d);
  if(ut && up>0){
    var start=new Date(Date.now()-up*1000);
    var hh=("0"+start.getHours()).slice(-2), mm=("0"+start.getMinutes()).slice(-2);
    var mins=Math.floor(up/60);
    ut.style.display="";
    ut.textContent="服务启动于 "+hh+":"+mm;
    ut.title="这个服务进程从 "+hh+":"+mm+" 跑到现在（"+dur(up)+"）。"+
             "改 config.json 会自动生效，但改了 chain_router.py 要重启服务才生效";
    if(mins<2) ut.style.color="#166534";   // 刚重启不久的标绿，好认
    else ut.style.color="";
  }
}
function loadState(){
  // resolve true/false 表示这轮成功没有：调度器靠它决定失败计数复位还是累加。
  // 以前这里没 return，调度器永远读到 undefined，退避计数只涨不落，5 秒轮询会退到 30 秒。
  return req("state","/_state").then(function(d){
    if(d===STALE || !d || !d.ok) return false;
    S.state=d; S.stateOk=true;
    headerPatch(d);
    // 以前红过一次就红到底：瞬时断一下（服务重启、网络抖动）之后
    // 明明恢复了，灯也不变回来。成功就该恢复绿色
    $("#livedot").style.background="#22c55e";
    return true;
  }).catch(function(){ S.stateOk=false; $("#livedot").style.background="#ef4444"; return false; });
}
/* 把拉回来的配置灌进 S.cfg。返回 true 表示内容确实变了（304/同串则 false），
   调用方据此决定要不要整页重绘。每次重建 S.cfg 对象——「放弃改动」靠的就是
   换一份全新数据把编辑中的旧引用整体作废。
   force=true：用户明确要求「以磁盘为准」（放弃改动/恢复备份/载入磁盘版本）。
   这时哪怕内容与现在全等也要落一份新对象并清掉保存条——"打一个字又删掉"
   这种情形内容全等，不 force 的话保存条永远留着，轮询也就永远让路了。 */
function applyCfg(d, force){
  if(!d||!d.ok) throw new Error("读不到配置");
  // 克隆一份再交给页面：缓存里那份要保持和磁盘一致（用户改的是 S.cfg，
  // 若共享同一个对象，改完又点「放弃改动」时会拿到已改脏的缓存，等于没放弃）
  var c=clone(d.config);
  c.listen_key="";
  if(!c.disabled || typeof c.disabled!=="object" || Array.isArray(c.disabled)) c.disabled={};
  Object.keys(c.providers).forEach(function(n){ c.providers[n].key=""; c.providers[n].key_clear=false; });
  var changed = !S.cfg || JSON.stringify(c)!==JSON.stringify(S.cfg);
  // meta 同理克隆：改名等处会就地改 meta.config.pid_names，共用引用会把缓存改脏，
  // 之后「放弃改动」拿回的 304 旧包就已经被污染了
  S.meta=clone(d); S.errors=[];
  // 内容没变（304 命中，或轮询拿回和现在一模一样的数据）：S.cfg 和保存条一律不动。
  // 否则用户正在编辑的改动会被这份"没变"的数据顶掉——轮询把人辛苦改的东西吃回去，
  // 保存条也跟着消失，看起来就是"才改了一半自己弹回去了"。
  if(!changed && !force) return false;
  S.cfg=c; cleanDirty();
  S.baseCfg=clone(c);   // 算「未保存的改动 N 处」的基准：分段切走的脏字段也要数到
  return true;
}
/* guard=true 只有轮询用：请求发出后用户改过配置（Store.gen 变了），
   这份数据就是过期的，直接丢掉——不然刚拖好的顺序、刚加的成员
   会被磁盘上的旧版本盖回去，保存条也跟着消失，看起来就是"自己弹回去了"。
   用户主动发起的读取（保存后、放弃改动、恢复备份）不带 guard，照旧覆盖。 */
function loadCfg(guard, force){
  return req("cfg","/_config",{guard:!!guard}).then(function(d){
    if(d===STALE) return false;   // 路上用户动过手：这轮当没看见，一个字都不写回页面
    return applyCfg(d, force);
  });
}

/* ---------------- 渲染入口 ---------------- */
var TITLES={chains:["路由组","一个组就是一条「排队等着试」的模型链，顺带看健康和调用"],
  providers:["供应商","接口地址和密钥"],aliases:["别名与默认","让客户端用熟悉的名字调你的组"],
  settings:["运行参数","超时、并发、隐私开关"],data:["数据与备份","配置文件、回退、导出"],
  rawlog:["运行日志","终端窗口里滚出来的那些字，重启清空"]};

// 临时输入框（没托管到 S.cfg 的那几个：加成员搜索、单独冷却秒数、
// 并发上限、耐心值）：整页重绘前先记下值，重绘后填回去。
// 以前它们一被 5 秒刷新整页重建就清空，打着字突然没了
function grabTempInputs(){
  var out={};
  [].forEach.call(document.querySelectorAll("#view [data-minput]"),function(el){
    if(el.value) out["minput|"+el.dataset.minput]=el.value;
  });
  ["cdsec","ccnum","tmnum"].forEach(function(id){
    var el=document.getElementById(id);
    if(el && el.value) out["id|"+id]=el.value;
  });
  return out;
}
function putTempInputs(st){
  var refill=[];
  [].forEach.call(document.querySelectorAll("#view [data-minput]"),function(el){
    var v=st["minput|"+el.dataset.minput];
    if(v){ el.value=v; refill.push(el.dataset.minput); }
  });
  ["cdsec","ccnum","tmnum"].forEach(function(id){
    var el=document.getElementById(id), v=st["id|"+id];
    if(el && v) el.value=v;
  });
  // 搜索框有字就把隐藏的下拉列表也照这个字填好，点开直接是过滤后的结果
  refill.forEach(function(g){ try{ mdropRefresh(g,false); }catch(_){} });
}
function render(){
  if(!S.cfg) return;
  var y=window.scrollY;
  var keepTemp=grabTempInputs();
  var t=TITLES[S.tab]||TITLES.chains;
  $("#ttl").textContent=t[0];
  $("#sub").textContent=t[1];
  [].forEach.call(document.querySelectorAll("#nav button"),function(b){
    b.classList.toggle("on", b.dataset.tab===S.tab);
  });
  if(window.innerWidth<=860){
    var cur=document.querySelector("#nav button.on");
    if(cur && cur.scrollIntoView) cur.scrollIntoView({inline:"center",block:"nearest"});
  }
  var html="";
  if(S.errors.length){
    html+='<div class="errbox"><b>还有 '+S.errors.length+' 处要改：</b><ul>';
    S.errors.forEach(function(e){
      html+='<li>'+esc(e.msg)+' <a href="#" data-act="goto" data-tab="'+esc(e.tab||"settings")+'"'+
        (e.path?' data-path="'+esc(JSON.stringify(e.path))+'"':'')+
        (e.grp?' data-grp="'+esc(e.grp)+'"':'')+
        ' style="color:#9b1c1c;font-weight:600">去改</a></li>';
    });
    html+='</ul></div>';
  }
  if(S.tab==="chains") html+=viewChains();
  else if(S.tab==="providers") html+=viewProviders();
  else if(S.tab==="aliases") html+=viewAliases();
  else if(S.tab==="settings") html+=viewSettings();
  else if(S.tab==="rawlog"){
    // 日志页签不走整页重绘：行 DOM 是增量维护的。容器不在就建一个，
    // 已经在就什么都不做（render 只负责切页签那一次，后续靠 2 秒的增量拉取）
    if(!document.getElementById("rlog-box")){
      $("#view").innerHTML=viewRawlog();
    }
    syncRawlog();
    // e6cbfcc 重写运行日志页时把这里原来的 setTimeout(startRawlog, 0) 删掉了，
    // 导致 2 秒轮询从不启动、进页面永远是空的。startRawlog 自带 st.timer 幂等守卫，
    // 重复进页签时重入是安全的。
    setTimeout(startRawlog, 0);   // 容器刚进文档，拉数据放下一拍
    return;
  }
  else html+=viewData();
  $("#view").innerHTML=html;
  applyAliasFilter(); applyProvFilter();   // 过滤条状态跟着整页重绘一起还原（日志页签走增量路径，不经过这里）
  Zones.html={};   // 整页 DOM 刚换过，分区去重缓存作废（否则第一次轮询会误判"没变"）
  // 动态分区（组卡片这类前缀:名字）跟着配置走：组删了旧条目就没人再用，
  // 不清掉的话每加删一次组就留一份选择器在内存里。下次 update 会按需现造
  Object.keys(Zones.defs).forEach(function(k){
    if(k.indexOf(":")>=0) delete Zones.defs[k];
  });
  putTempInputs(keepTemp);
  syncTestButtons();
  initSortable();
  window.scrollTo(0,y);
  buildOutline();   // 放在 scrollTo 之后：高亮要按最终滚动位置算
}


/* ---------------- 路由组页 ---------------- */
/* 最近调用分页：状态放内存（S.logPage/S.logSize），刷新页面回到第 1 页。
   0 表示"全部"——条数不多时一屏看完最省事。 */
var LOG_SIZES=[20,50,100,200,0];
var CALLS_KEEP=1200;  /* 跟后端 state.CALLS_KEEP 同一个数，只用于文案提示 */
function logsAll(){
  var st=S.state;
  return (st&&st.logs)||[];
}
function logPageState(){
  var all=logsAll();
  var size=S.logSize;
  if(size===undefined||size===null) size=50;
  var per=size>0?size:all.length||1;
  var pages=Math.max(1, Math.ceil(all.length/per));
  var cur=Math.min(Math.max(1, S.logPage||1), pages);
  return {all:all, size:size, per:per, pages:pages, page:cur,
          rows:all.slice((cur-1)*per, (cur-1)*per+per)};
}
function logWhen(x){
  if(!x.ts) return x.time||"";
  var d=new Date(x.ts*1000), now=new Date();
  var hh=("0"+d.getHours()).slice(-2)+":"+("0"+d.getMinutes()).slice(-2)+":"+("0"+d.getSeconds()).slice(-2);
  // 今天的只写时分秒；不是今天的补上日期，不然翻到昨天还以为是刚才
  if(d.toDateString()===now.toDateString()) return hh;
  return (d.getMonth()+1)+"/"+d.getDate()+" "+hh.slice(0,5);
}
function pagerHtml(lp){
  if(lp.pages<=1) return "";
  var h='<div class="pager">';
  h+='<button class="btn sm" data-act="logpage" data-page="1"'+(lp.page<=1?' disabled':'')+'>第一页</button>';
  h+='<button class="btn sm" data-act="logpage" data-page="'+(lp.page-1)+'"'+(lp.page<=1?' disabled':'')+'>上一页</button>';
  h+='<span class="dim2">第 '+lp.page+' / '+lp.pages+' 页</span>';
  h+='<button class="btn sm" data-act="logpage" data-page="'+(lp.page+1)+'"'+(lp.page>=lp.pages?' disabled':'')+'>下一页</button>';
  h+='<button class="btn sm" data-act="logpage" data-page="'+lp.pages+'"'+(lp.page>=lp.pages?' disabled':'')+'>最后一页</button>';
  return h+'</div>';
}
/* 这一行要不要带「转了 N 次 / 跳过 M 个」，以及能不能点开。
   分开算：跳过不算转，但跳过本身也是要看的信息（否则「为什么轮次直接跳到后面那个成员」永远查不到）。
   能点开的条件不是「转过人」，而是「点开有东西看」：一次就成功的不行。 */
function logMeta(x){
  var att=x.attempts||[];
  var turns=att.filter(function(a){ return !a.ok && !a.skip; }).length;
  var skips=att.filter(function(a){ return a.skip; }).length;
  var badge=[];
  if(turns) badge.push("转了 "+turns+" 次");
  if(skips) badge.push("跳过 "+skips+" 个");
  return {turns:turns, skips:skips, badge:badge.join(" · "),
          canopen: att.length>1 || (att.length===1 && !att[0].ok)};
}
/* 展开状态按「哪一条记录」记，不按行号：轮询每 5 秒重绘一次，
   按行号记的话翻个页、来了条新记录，展开的位置就跑到别人身上去了。 */
function logKey(x){
  // 后端给了稳定 id 就用它（新的都有）；老记录没有 id 才退回拼时间+成员。
  // 进行中的行也会先占一个 id，转成完成态时 id 不变，展开状态就不会跳走。
  if(x && x.id) return "id:"+x.id;
  return (x.ts||0)+"|"+(x.time||"")+"|"+(x.member||"")+"|"+(x.ms||0);
}
/* ---------------- 成员历史弹层 ----------------
   点成员名弹出它的全部调用历史：完整历史 = 全局记录里属于它的行 ∪ 它自己的
   快照，按 id 去重、时间倒序、分页（每页 20/50/100 可调，默认 50）。
   走独立接口 /_member_history，不塞进轮询体——点成员才拉一次，翻页再拉。 */
function mhistKey(x){
  if(x && x.id) return "id:"+x.id;
  return (x.ts||0)+"|"+(x.time||"")+"|"+(x.member||"")+"|"+(x.ms||0);
}
// 会话格：emoji 负责一眼认出，后面小字短号负责精确对照。点开看这个会话
// 的完整历史。老记录没存会话就显示「—」，不猜。
function sessCell(x){
  var s=(x&&x.sess)||"";
  if(!s) return '<td class="dim">—</td>';
  var em=(x.semoji||"");
  return '<td class="nowrap"><a href="javascript:void 0" class="sesslink" '+
    'data-act="session-history" data-sess="'+esc(s)+'" '+
    'title="看看这个会话一共跑过哪些请求">'+(em?'<span class="semoji">'+em+'</span>':'')+
    '<span class="mono dim2 sesscode">#'+esc(s)+'</span></a></td>';
}
function mhistRowHtml(x, ri, sessMode){
  var okk=(x.ok===true)||(x.ok==null&&(x.result==="成功"||x.result==="成功（已裁剪重试）"));
  var m=logMeta(x);
  var tk=tokOf(x);
  var estOut=!!(x.est && x.tout==null);
  var open = S.mhist && S.mhist.open && S.mhist.open[mhistKey(x)];
  return '<tr class="logrow'+(m.canopen?" canopen":"")+(open?" open":"")+'"'+
    (m.canopen?' data-act="mhist-open" data-row="'+ri+'" title="点开看这一次内部过了哪些模型、为什么换人"':'')+'>'+
    '<td class="dim2" style="white-space:nowrap">'+esc(logWhen(x))+'</td><td>'+esc(x.group)+'</td>'+
    // 会话历史里满屏都是同一个会话，第三列换成「模型」才有信息量
    (sessMode?'<td class="mono">'+esc(x.member||"—")+'</td>':sessCell(x))+
    '<td><span class="tag '+(okk?"ok":"bad")+'">'+esc(x.result)+'</span>'+
      (m.badge?' <span class="dim2" style="font-size:11.5px">'+m.badge+'</span>':'')+'</td>'+
    '<td class="num dim2">'+fmtMs(x.ms)+'</td>'+
    tokCell(tk&&tk.tin,"tokio",x,"输入")+
    tokCell(tk&&tk.tout,"tokio",x,"输出",estOut)+
    tokCell(tk&&tk.cache,"tokio",x,"缓存命中",false,tokCacheWhy(x))+
    tokCell(tk&&tk.tot,"tot",x,"合计")+
    rawBtnHtml(x)+
    '</tr>'+
    (open?attemptsRow(x):"");
}
function mhistPager(pages, cur){
  if(pages<=1) return "";
  return '<button class="btn sm" data-act="mhist-page" data-page="1"'+(cur<=1?' disabled':'')+'>第一页</button>'+
    '<button class="btn sm" data-act="mhist-page" data-page="'+(cur-1)+'"'+(cur<=1?' disabled':'')+'>上一页</button>'+
    '<span class="dim2" style="font-size:11.5px;margin:0 2px">第 '+cur+' / '+pages+' 页</span>'+
    '<button class="btn sm" data-act="mhist-page" data-page="'+(cur+1)+'"'+(cur>=pages?' disabled':'')+'>下一页</button>'+
    '<button class="btn sm" data-act="mhist-page" data-page="'+pages+'"'+(cur>=pages?' disabled':'')+'>最后一页</button>';
}
/* 弹层里真正吃纵向滚动的是 .db（.dialog.wide .db 限高 70vh 可滚），.tw 只负责横滚。
   选择器用逗号分组：真实 DOM 里 .db 一定在，读它；没有 .db 时退回 .tw。 */
function mhistScrollTopOf(m){
  if(!m || !m.querySelector) return 0;
  var t=m.querySelector(".db, .tw");
  return t? (t.scrollTop||0) : 0;
}
/* 弹层的行只由这一个函数生成：重建弹层（renderMhist）与轮询只换数据（mhistRefresh）
   共用它，保证两条路径画出来的行逐行一致，不会出现「刷新一次换一套行」。 */
function mhistTbodyHtml(s){
  return (s.rows||[]).map(function(x,ri){ return mhistRowHtml(x,ri,s.kind==="sess"); }).join("");
}
/* 弹层顶上「共 N 条 · M 条进行中」那段文字。带 <b> 是为了把进行中数染成琥珀色，
   所以刷新时用 innerHTML 换这一段，改的是这一个小 span，不碰旁边每页条数的下拉。 */
function mhistCountText(s, liveList){
  var t="共 "+(s.total||0)+" 条";
  if(liveList && liveList.length) t+=" · <b style=\"color:#b45309\">"+liveList.length+" 条进行中</b>";
  return t;
}
function openMemberHistory(member){
  if(!member) return;
  // 传进来的是 pid 串：标题按显示名给人看，查询用 pid 串（后端按串精确匹配，
  // 显示名会认不出——历史落盘写的是显示名，但后端有翻译兜底，pid 稳）
  S.mhist={kind:"member", key:member, title:dispName(member), page:1, size:50, total:0, rows:[], open:{}};
  renderMhist(true);
  mhistFetch();
  Live.fetch();
}
// 会话历史：从「会话」格里的短号点进来，看这个会话一共跑过哪些请求。
// 和成员历史共用一套弹层，只是数据源换成 /_session_history。
function openSessionHistory(sess){
  if(!sess) return;
  S.mhist={kind:"sess", key:sess, page:1, size:50, total:0, rows:[], open:{}};
  renderMhist(true);
  mhistFetch();
  Live.fetch();
}
function closeMhist(){
  var m=$("#mask");
  m.classList.remove("on"); m.innerHTML=""; m.onclick=null;   // dialog() 留下的旧处理别带到这里
  if(window.mhistEsc){ document.removeEventListener("keydown", window.mhistEsc); window.mhistEsc=null; }
  S.mhist=null;
}
function mhistBindClose(){
  // Esc 关掉弹层。document 委托一次只绑一次（重绘不重复绑）。
  // 注意挂 window 的名字不能叫 mhistKey——那名字已经被行键函数占了
  if(!window.mhistEsc){
    window.mhistEsc=function(ev){
      if(ev.key==="Escape" && S.mhist && !S.rawview){ ev.preventDefault(); closeMhist(); }
    };
    document.addEventListener("keydown", window.mhistEsc);
  }
}
function renderMhist(resetScroll){
  var s=S.mhist; if(!s) return;
  var m=$("#mask");
  var pages=Math.max(1, Math.ceil(s.total/s.size));
  var isSess = s.kind==="sess";
  var liveList=Live.filterFor(isSess?"sess":"member", s.key);
  var body;
  if(!s.rows.length && !liveList.length){
    body='<div class="dim" style="padding:26px 18px;text-align:center">'+
      (isSess?"这个会话还没有能翻到的记录":"这个模型还没有调用记录")+'</div>';
  }else{
    body='<div class="mhist-bar">'+
      '<span class="dim2" id="mhist-cnt" style="font-size:12px">'+mhistCountText(s,liveList)+'</span>'+
      '<label class="dim2" style="font-size:12px">每页 '+
        '<select class="inp" data-mhistsize="1" style="width:70px;padding:2px 6px;font-size:12px">'+
          [20,50,100].map(function(n){ return '<option value="'+n+'"'+(s.size===n?" selected":"")+'>'+n+'</option>'; }).join("")+
        '</select> 条</label>'+
      '<span class="mhist-hint">按时间倒序，最新在上。点带「转了 N 次 / 跳过 M 个」的行能展开内部明细。</span></div>'+
      '<div class="tw"><table><tr><th>时间</th><th>组</th>'+
        (isSess?'<th>模型</th>':'<th class="hs">问的什么</th>')+
        '<th>结果</th><th class="num">耗时</th>'+
        '<th class="num tokio">输入</th><th class="num tokio">输出</th>'+
        '<th class="num tokio" title="这次输入里有多少 token 是从上游缓存读的（上游报的，不估算）">缓存</th>'+
        '<th class="num">合计</th><th>原始回复</th></tr>'+
      // 已完成的行单独占一个 tbody：上面 data-live="1" 那个是 Live.fill 装进行中行的，
      // 两个必须分开，否则 Live.fill 每次重写都会把已完成行一起抹掉。
      '<tbody data-live="1" data-lvmode="'+(isSess?"sess":"member")+'" data-lvkey="'+esc(s.key)+'"></tbody>'+
      '<tbody data-mhrows="1">'+mhistTbodyHtml(s)+'</tbody>'+
      '</table></div>';
  }
  // 重建前先把滚动位置抄下来，重建完写回去——不这么做，新节点 scrollTop 归零，
  // 用户滚到下面刷新一下就被弹回顶部。
  var top=mhistScrollTopOf(m);
  m.innerHTML=
    '<div class="dialog wide" role="dialog" aria-modal="true">'+
      '<div class="dh" id="mhist-ttl">'+esc(isSess?"#"+s.key:(s.title||s.key))+
        ' <span class="dim2" style="font-weight:400;font-size:12px">'+
        (isSess?"这个会话的全部请求":"的调用历史")+'</span></div>'+
      '<div class="db">'+body+'</div>'+
      '<div class="mhist-foot"><span id="mhist-pager">'+mhistPager(pages,s.page)+'</span>'+
        '<span style="flex:1"></span>'+
        '<button class="btn ghost" data-act="mhist-close">关闭</button></div>'+
    '</div>';
  m.classList.add("on");
  mhistBindClose();
  // 点遮罩空白处关掉（点弹层内部不关）
  var opened=Date.now();
  m.onclick=function(ev){
    if(ev.target===m && Date.now()-opened>250) closeMhist();
  };
  var c=m.querySelector(".db, .tw");
  if(c) c.scrollTop = resetScroll ? 0 : top;   // true=打开/翻页/换每页条数，归零；false=展开收起，留原位
  // 记下这次的页数+页码：mhistRefresh 据此判断分页条要不要重画（页数没变就别动按钮）
  s._pages=pages+"|"+s.page;
}
/* 只换数据、不拆 DOM：轮询每来一条/跑完一条就走这条，弹层外壳、分页按钮、
   每页条数的下拉一个都不动，所以不会闪白、也不会把滚动位置冲掉。 */
function mhistRefresh(){
  var s=S.mhist; if(!s) return;
  if(S.rawview) return;   // 原始回复弹层正占着遮罩：这时重建历史表是白做（关掉时会整体重建回来）
  var m=$("#mask");
  var tb=m && m.querySelector && m.querySelector('[data-mhrows="1"]');
  if(!tb){ renderMhist(false); return; }   // 外壳还没建好（比如还停在空状态）：退化成重建，不留空指针
  var isSess = s.kind==="sess";
  var liveList=Live.filterFor(isSess?"sess":"member", s.key);
  tb.innerHTML=mhistTbodyHtml(s);
  var cnt=m.querySelector("#mhist-cnt");
  if(cnt) cnt.innerHTML=mhistCountText(s,liveList);
  var pages=Math.max(1, Math.ceil(s.total/s.size)), sig=pages+"|"+s.page;
  if(sig!==s._pages){                       // 页数/页码变了才重画，别让按钮停在过期状态
    s._pages=sig;
    var pg=m.querySelector("#mhist-pager"); if(pg) pg.innerHTML=mhistPager(pages,s.page);
  }
}
function mhistFetch(resetScroll){
  var s=S.mhist; if(!s) return;
  var isSess = s.kind==="sess";
  var url = isSess
    ? "/_session_history?sess="+encodeURIComponent(s.key)+"&page="+s.page+"&size="+s.size
    : "/_member_history?member="+encodeURIComponent(s.key)+"&page="+s.page+"&size="+s.size;
  var bad = isSess?"读不到这个会话的历史":"读不到这个模型的历史";
  return fetch(url,{cache:"no-store"}).then(function(r){ return r.json(); }).then(function(d){
    if(!d || !d.ok){ toast(bad,"bad"); return; }
    s.total=d.total||0; s.rows=d.rows||[]; s.page=d.page||1;
    // 数据回来默认只换行（轮询补完成态、完成一条补一次都走这儿，不拆外壳）；
    // 翻页/换每页条数这类「内容整页换了」的，传 true 让滚动归零。
    if(resetScroll) renderMhist(true); else mhistRefresh();
  }).catch(function(){ toast(bad,"bad"); });
}
/* ---------------- 原始回复弹层（Item 517 / 519） ----------------
   点调用行上的「原始回复」才拉 /_raw 开弹层，默认永不展开。
   里面是网关处理之前上游回复的原样：标记没修、DSML 没删、思考没剥。
   Item 519 起流式段不再逐行堆帧，而是拼装成人读的「最终形态」：
   思考（reasoning_content/reasoning）、正文（content）、工具调用（tool_calls）
   各归各位做块标注；finish_reason、usage、[DONE] 这些关键标识照露不误、
   不做剔除。拼不进去的行（SSE 注释、别家协议的帧）进兜底原样区，
   一行不丢。非流式整包通常是一行 JSON，缩进开看（只动空白、内容不改）。
   复制按钮给的永远是原文。代码面板暗色终端式分层，长行容器内自动换行。 */
function rawBtnHtml(x){
  // 调用行最后一格：有 id 才给按钮（没 id 的老记录查不到，显示破折号）
  var id=(x&&x.id)||"";
  if(!id) return '<td><span class="dim2" title="这条记录没有存原始回复">—</span></td>';
  return '<td><button class="btn sm" data-act="rawview" data-rid="'+esc(id)+'" title="看这次上游回复处理前的原样（标记、DSML、思考都还在）">原始回复</button></td>';
}
function fmtB(n){
  n=Number(n)||0;
  if(n<1024) return n+" B";
  if(n<1024*1024) return (n/1024).toFixed(1)+" KB";
  return (n/1024/1024).toFixed(2)+" MB";
}
/* Item 519：流式帧拼装纯函数——把一段 stream 文本解析成「最终形态」的结构。
   认 OpenAI 兼容的 chat.completion.chunk 形状：delta.reasoning_content /
   delta.reasoning（思考）、delta.content（正文）、delta.tool_calls（工具调用，
   按 index 合并 arguments 碎片）、choice.finish_reason、帧级 usage、[DONE]。
   认不出的帧（别家协议的 data、坏 JSON、SSE 注释行）原样收进 raw 兜底，
   全程不抛错、不丢行。
   返回：{think, content, tools:[{index,id,name,args}], finish:[], usage, model,
            role, done, frames, raw:[], blank} */
function rawAssembleStream(text){
  var out={think:"",content:"",tools:[],finish:[],usage:null,model:"",role:"",
           done:false,frames:0,raw:[],blank:0};
  var lines=String(text==null?"":text).split("\n");
  for(var li=0; li<lines.length; li++){
    var line=lines[li];
    if(!line.trim()){ out.blank++; continue; }
    // 非 data: 行（: ping 这类 SSE 注释、event:/id:/retry: 字段行）不进拼装，收进兜底
    if(!/^data:/i.test(line)){ out.raw.push(line); continue; }
    var payload=line.replace(/^data:/i,"").replace(/^[ \t]+/,"");
    if(payload==="[DONE]"){ out.done=true; out.frames++; continue; }
    var obj=null;
    try{ obj=JSON.parse(payload); }catch(e){ obj=null; }
    if(!obj || typeof obj!=="object" || obj instanceof Array){
      out.raw.push(line); continue;      // 坏 JSON 或不是对象：兜底原样
    }
    var got=false;
    var chs=obj.choices;
    if(chs && chs.length){
      for(var ci=0; ci<chs.length; ci++){
        var ch=chs[ci];
        if(!ch || typeof ch!=="object") continue;
        var d=ch.delta;
        if(d && typeof d==="object"){
          var rc=d.reasoning_content;
          if(rc==null) rc=d.reasoning;   // 两种字段名都认（项目的 reasoning_field 可切）
          if(typeof rc==="string" && rc){ out.think+=rc; got=true; }
          if(typeof d.content==="string" && d.content){ out.content+=d.content; got=true; }
          var tcs=d.tool_calls;
          if(tcs && tcs.length){
            for(var ti=0; ti<tcs.length; ti++){
              var one=tcs[ti];
              if(!one || typeof one!=="object") continue;
              var idx=(typeof one.index==="number")?one.index:-1;
              var slot=null;
              for(var si=0; si<out.tools.length; si++){
                if(out.tools[si].index===idx){ slot=out.tools[si]; break; }
              }
              if(!slot){
                slot={index:(idx>=0?idx:out.tools.length), id:"", name:"", args:""};
                out.tools.push(slot);
              }
              if(typeof one.id==="string" && one.id && !slot.id) slot.id=one.id;
              var fn=one.function;
              if(fn && typeof fn==="object"){
                if(typeof fn.name==="string" && fn.name && !slot.name) slot.name=fn.name;
                if(typeof fn.arguments==="string") slot.args+=fn.arguments;
              }
            }
            got=true;
          }
          if(typeof d.role==="string" && d.role && !out.role) out.role=d.role;
        }
        var fr=ch.finish_reason;
        if(typeof fr==="string" && fr && out.finish.indexOf(fr)<0){ out.finish.push(fr); got=true; }
      }
    }
    if(obj.usage && typeof obj.usage==="object"){ out.usage=obj.usage; got=true; }
    if(typeof obj.model==="string" && obj.model && out.model.indexOf(obj.model)<0){
      out.model=(out.model?out.model+"、":"")+obj.model;
    }
    // 认出来的帧计帧数；认不出的（如别家协议的 data 帧）退化成原样行，不硬认
    if(got) out.frames++; else out.raw.push(line);
  }
  return out;
}
/* Item 519：拼装结果的块渲染。每个块一个标签头（思考/正文/工具调用），
   内容就是拼好的文本，一个字符不动 */
function rawBlkHtml(kind, label, body){
  return '<div class="rawblk '+kind+'"><div class="rawblk-h"><span class="rawblk-tag">'+label+
         '</span></div><pre class="rawpre" tabindex="0">'+esc(body)+'</pre></div>';
}
/* 工具调用块：arguments 是逐帧拼起来的字符串，能按 JSON 解析就缩进开看
   （只动空白），解析不了原样展示，不硬套 */
function rawToolsHtml(tools){
  var h='<div class="rawblk tool"><div class="rawblk-h"><span class="rawblk-tag">工具调用（tool_calls）· '+
        tools.length+' 个</span></div>';
  for(var i=0;i<tools.length;i++){
    var t=tools[i]||{};
    h+='<div class="rawtool-h">#'+((t.index==null)?0:t.index)+' · '+esc(t.name||"(上游没给名字)")+
       ((t.id)?(' · id='+esc(t.id)):'')+'</div>';
    var arg=(t.args||""), note="";
    if(arg){
      try{ arg=JSON.stringify(JSON.parse(arg),null,2);
            note='<div class="rawnote">arguments 已按 JSON 缩进（只动空白，内容未改）</div>'; }
      catch(e){}
    }
    h+='<pre class="rawpre" tabindex="0">'+esc(arg||"(arguments 是空的)")+'</pre>'+note;
  }
  return h+'</div>';
}
/* 把一段流式拼成最终形态：思考/正文/工具调用各归各位块标注；
   关键标识（finish_reason、usage、model、[DONE]）在 meta 带全露出不剔除；
   没拼进去的行（SSE 注释、认不出的帧）进收起的兜底原样区，一行不丢 */
function rawStreamBodyHtml(text){
  var a=rawAssembleStream(text);
  var h='';
  if(a.think) h+=rawBlkHtml('think','思考（reasoning_content）',a.think);
  if(a.content) h+=rawBlkHtml('body','正文（content）',a.content);
  if(a.tools.length) h+=rawToolsHtml(a.tools);
  var meta=[];
  meta.push(a.finish.length?('finish_reason='+esc(a.finish.join('、'))):'finish_reason=(上游没给)');
  if(a.usage) meta.push('usage='+esc(JSON.stringify(a.usage)));
  if(a.model) meta.push('model='+esc(a.model));
  if(a.role) meta.push('role='+esc(a.role));
  meta.push('数据帧 '+a.frames+' 条');
  meta.push(a.done?'[DONE] 已收到':'[DONE] 没等到');
  if(a.blank) meta.push('空行 '+a.blank);
  h+='<div class="rawmeta">'+meta.join('<span class="rawmeta-sep">·</span>')+'</div>';
  if(a.raw.length){
    h+='<details class="rawother"><summary>没拼进上文的原始行 · '+a.raw.length+
       ' 行（SSE 注释 / 认不出的帧，原样）</summary>'+
       '<pre class="rawpre" tabindex="0">'+esc(a.raw.join('\n'))+'</pre></details>';
  }
  if(!a.think && !a.content && !a.tools.length && !a.raw.length){
    h+='<div class="rawnote">这段流式里没解析出内容，也没有可展示的原样行</div>';
  }
  return h;
}
function rawSegHtml(seg, i, total){
  var isStream=(seg&&seg.kind==="stream");
  var who=(seg&&seg.member)?(" · "+esc(seg.member)):"";
  var text=(seg&&seg.text)||"";
  var h='<div class="rawseg">';
  h+='<div class="rawseg-h"><span>段 '+(i+1)+(total>1?(" / "+total):"")+' · '+
    (isStream?"流式帧（拼装成最终形态）":"非流式整包")+who+'</span>'+
    '<span class="dim2">'+text.length+' 字</span></div>';
  if(isStream){
    // 流式段：拼装成人读的完整回复（Item 519）。认不出的帧进兜底原样区，
    // 一行不丢；复制原文按钮走的仍是存储原文，跟这里各走各的。
    if(text) return h+rawStreamBodyHtml(text)+'</div>';
    h+='<div class="rawnote">这段流式是空的，没有可拼装的内容</div>';
    return h+'</div>';
  }
  var shown=text, note="";
  if(text){
    // 非流式整包一般是上游发来的一行 JSON：缩进开看。解析不了（上游发了
    // 别的东西）就原样展示，不硬套。
    try{ shown=JSON.stringify(JSON.parse(text),null,2); note="已按 JSON 缩进展示（只动空白，内容未改）"; }
    catch(e){ note="不是标准 JSON，按原样展示"; }
  }
  h+='<pre class="rawpre" tabindex="0">'+esc(shown)+'</pre>';
  if(note) h+='<div class="rawnote">'+note+'</div>';
  return h+'</div>';
}
function openRawView(rid){
  if(!rid) return;
  S.rawview={id:rid, state:"loading", doc:null, err:""};
  renderRawView();
  fetch("/_raw?id="+encodeURIComponent(rid),{cache:"no-store"})
    .then(function(r){ return r.json(); })
    .then(function(d){
      if(!S.rawview || S.rawview.id!==rid) return;   // 已关掉或换了别的：这份响应作废
      if(!d || d.ok===false || d.errors){
        S.rawview.state="err";
        S.rawview.err=(d&&d.errors&&d.errors[0])||"读不到这份原始回复";
      }else{ S.rawview.state="ok"; S.rawview.doc=d; }
      renderRawView();
    })
    .catch(function(){
      if(!S.rawview || S.rawview.id!==rid) return;
      S.rawview.state="err"; S.rawview.err="网络异常，拉不到这份原始回复";
      renderRawView();
    });
}
function closeRawView(){
  if(!S.rawview) return;
  var hadMhist=!!S.mhist;
  S.rawview=null;
  if(window.rawEsc){ document.removeEventListener("keydown", window.rawEsc); window.rawEsc=null; }
  if(hadMhist){ renderMhist(false); return; }   // 从成员/会话历史弹层里点开的：退回那个弹层
  var m=$("#mask");
  m.classList.remove("on"); m.innerHTML=""; m.onclick=null;
}
function rawViewBindClose(){
  // Esc 关原始回复弹层。历史弹层那头的 Esc 见到 S.rawview 就让位，两个不打架。
  if(!window.rawEsc){
    window.rawEsc=function(ev){
      if(ev.key==="Escape" && S.rawview){ ev.preventDefault(); closeRawView(); }
    };
    document.addEventListener("keydown", window.rawEsc);
  }
}
function rawCopy(){
  var s=S.rawview; if(!s||!s.doc) return;
  var segs=s.doc.segments||[];
  // 复制的是存的原文：页面上看的可能缩进了，复制出去必须是原文
  var t=segs.map(function(x){ return (x&&x.text)||""; }).join("\n\n");
  var done=function(okc){
    toast(okc?"已复制原文（未排版的原始文本）":"复制失败：浏览器没给剪贴板权限，请手动选中复制", okc?"":"bad");
  };
  try{
    navigator.clipboard.writeText(t).then(function(){ done(true); }, function(){ rawLegacyCopy(t,done); });
  }catch(e){ rawLegacyCopy(t,done); }
}
function rawLegacyCopy(t, done){
  var okc=false;
  try{
    var ta=document.createElement("textarea");
    ta.value=t; ta.style.position="fixed"; ta.style.opacity="0";
    document.body.appendChild(ta); ta.select();
    okc=document.execCommand("copy");
    ta.remove();
  }catch(_){}
  done(okc);
}
function renderRawView(){
  var s=S.rawview; if(!s) return;
  var m=$("#mask");
  var body;
  if(s.state==="loading"){
    body='<div class="dim" style="padding:26px 18px;text-align:center">正在拉取原始回复…</div>';
  }else if(s.state==="err"){
    body='<div class="dim" style="padding:26px 18px;text-align:center">'+esc(s.err||"读不到这份原始回复")+'</div>';
  }else{
    var doc=s.doc||{};
    var segs=doc.segments||[];
    if(!segs.length){
      body='<div class="dim" style="padding:26px 18px;text-align:center">这份原始回复是空的，没有可看的内容</div>';
    }else{
      body='<div class="rawwrap">';
      for(var i=0;i<segs.length;i++) body+=rawSegHtml(segs[i], i, segs.length);
      if(doc.truncated){
        body+='<div class="rawnote" style="color:#92400e">⚠ 这条回复超过了存储上限：只存下前 '+
          fmtB(doc.size||0)+'，后面还有 '+fmtB(doc.dropped||0)+' 没存进来。</div>';
      }
      body+='</div>';
    }
  }
  m.innerHTML=
    '<div class="dialog rawdlg" role="dialog" aria-modal="true" aria-labelledby="raw-ttl">'+
      '<div class="dh" id="raw-ttl">原始回复 · <span class="dim2" style="font-weight:400;font-size:12px">'+
        esc(s.id)+'</span></div>'+
      '<div class="db">'+body+'</div>'+
      '<div class="df">'+
        (s.state==="ok"&&s.doc&&(s.doc.segments||[]).length?
          '<button class="btn ghost" data-act="raw-copy" title="复制未排版的原始文本">复制原文</button>':'')+
        '<button class="btn" data-act="raw-close">关闭</button>'+
      '</div>'+
    '</div>';
  m.classList.add("on");
  rawViewBindClose();
  // 点遮罩空白处关掉（点弹层内部不关）；加 250ms 缓冲防误触
  var opened=Date.now();
  m.onclick=function(ev){
    if(ev.target===m && Date.now()-opened>250) closeRawView();
  };
  var cb=m.querySelector('.df .btn:last-child');
  if(cb && cb.focus) cb.focus();
}
/* ---------------- 每次请求的 token ----------------
   只摆上游真报的三个数：输入 / 输出 / 合计。老记录里我们只存过输出，
   失败的请求一个数都没有——缺就显示「—」并说清为什么，绝不拿 0 冒充
   「这次没花钱」，那是最误导人的一种整齐。 */
function fmtTok(n){
  if(n==null||n===""||!isFinite(Number(n))) return "";
  // 千分位：长上下文动辄十几万 token，一长串数字扫起来分不出量级
  return String(Math.round(Number(n))).replace(/\B(?=(\d{3})+(?!\d))/g,",");
}
function tokOf(x){
  var out=(x.tout!=null?x.tout:(x.tok?x.tok:null));
  var tin=(x.tin!=null?x.tin:null);
  var cache=(x.tcache!=null&&x.tcache>0?x.tcache:null);
  var tot=(x.ttot!=null?x.ttot:((tin!=null&&out!=null)?(Number(tin)+Number(out)):null));
  if(tin==null&&out==null&&tot==null&&cache==null) return null;
  return {tin:tin, tout:out, cache:cache, tot:tot};
}
/* 这一格为什么是空的：没跑完 / 老记录 / 上游就是没报——三种原因不能混成一句 */
function tokMissWhy(x){
  if(x.ok===false) return "这次请求没跑完，上游没报用量";
  if(x.tin==null&&x.ttot==null&&x.tout==null&&x.tok)
    return "这条记录早于 token 统计，只补得出输出数";
  return "上游没在这次响应里报用量";
}
/* 缓存那一列为什么是空的：上游压根没报这个字段，最常见的真相是
   中转站把它丢了——不是这次真的一次都没命中。 */
function tokCacheWhy(x){
  if(x.ok===false) return "这次请求没跑完，上游没报用量";
  if(x.tin==null&&x.ttot==null&&x.tout==null) return "这条记录早于 token 统计";
  return "上游这次没报缓存命中数（不一定是没命中，可能是中转站没透传这个字段）";
}
function tokCell(v, cls, x, label, est, missWhy){
  var s=fmtTok(v), k="num"+(cls?" "+cls:"");
  if(!s) return '<td class="'+k+'"><span class="dim2" title="'+
                esc(missWhy||tokMissWhy(x))+'">—</span></td>';
  var why=(est?"上游没报输出 token，这是按字数估的，只当参考：":"")+label+" "+v+" token";
  return '<td class="'+k+'" title="'+esc(why)+'">'+(est?"≈":"")+s+'</td>';
}
var KIND_CN={risk:"风控限制",quota:"额度用尽",auth:"密钥不对",transient:"限流/抖动",
             missing:"模型不存在",request:"请求被拒",context:"上下文超长",other:"其他"};
/* 点开一行后长出来的灰底小表：这一轮内部到底试了谁、谁先倒、为什么换人。
   收起时一个字都不多占，表格宽度不变。 */
function attemptsRow(x, lp){
  var list=x.attempts||[];
  // 「试了几个成员」要按人去重：原地重试会在同一成员上连打几次，那是 1 个人
  // 被打了 N 次，不该让人以为换了 N 个模型。真打了更多次时另外注明。
  var seen={}, mcount=0;
  list.forEach(function(a){ if(a.member&&!seen[a.member]){ seen[a.member]=1; mcount++; } });
  var extra = list.length>mcount ? ("，共打了 "+list.length+" 次") : "";
  var h='<tr class="logdetail"><td colspan="11"><div class="attbox">'+
        '<div class="atth">这次请求内部试了 '+mcount+' 个'+extra+'（从上往下按先后顺序）</div>';
  list.forEach(function(a,i){
    var cls = a.skip ? "dim2" : (a.ok ? "ok" : "bad");
    var tag = a.skip ? "跳过" : (a.ok ? "成功" : "失败");
    var why = a.why||"";
    if(!a.skip && a.kind && KIND_CN[a.kind]) why = KIND_CN[a.kind]+(why?"："+why:"");
    // 上游有时回一整段 HTML 错误页，铺满格子没法看：屏幕上截短，原文放 title
    var show = why.length>70 ? why.slice(0,70)+"…" : why;
    h+='<div class="att"><span class="attn">'+(i+1)+'</span>'+
       '<span class="attm mono">'+esc(dispName(a.member||""))+'</span>'+
       '<span class="tag '+cls+'">'+tag+'</span>'+
       '<span class="attw" title="'+esc(a.why||"")+'">'+esc(show||"——")+'</span>'+
       '<span class="dim2" style="white-space:nowrap">'+(a.ms?fmtMs(a.ms):"")+'</span></div>';
  });
  if(!list.length) h+='<div class="att dim2">这条记录没存内部明细（是本功能上线前的旧记录）</div>';
  return h+'</div></td></tr>';
}
/* ---------------- 进行中的调用（实时） ----------------
   后端一收到请求就登记一条 LIVE，页面把它和已完成记录拼在同一张表最上面。
   数字不能每轮询一次蹦一下：两帧之间按「全程平均速度」本地线性补，
   耗时本身按本地时钟自然走，所以看得到秒数和 tok 在动。
   锁都在后端；这里只有前端状态。 */
function fmtElapsed(sec){
  sec=Math.max(0,sec);
  if(sec<60) return sec.toFixed(1)+"s";
  var m=Math.floor(sec/60), s=Math.floor(sec%60);
  return m+"m "+("0"+s).slice(-2)+"s";
}
/* 已完成记录的耗时：10 秒以内用毫秒（快的就是要比出谁更快），
   再长跟进行中的 fmtElapsed 一样用秒/分秒——「123456ms」没法一眼看懂 */
function fmtMs(ms){
  ms=Math.max(0,Number(ms)||0);
  if(ms<10000) return Math.round(ms)+"ms";
  if(ms<60000) return (ms/1000).toFixed(1)+"s";
  var m=Math.floor(ms/60000), s=Math.floor(ms%60000/1000);
  return m+"m "+("0"+s).slice(-2)+"s";
}
function liveRowHtml(x, mode){
  var c=Live.calc(x);
  var open=!!Live.open[x.id];
  // 只有主表支持点开内部明细：弹层里列数不同，展开行会错位，先不给
  var canopen=(mode==="main")&&((x.attempts&&x.attempts.length>1)||x.tries>1);
  var tm=x.started_ms? logWhen({ts:Math.floor(x.started_ms/1000)}) : "";
  var okTag=x.stream?"🔴 流式":"🔴 等待中";
  var badge=x.tries>1?' <span class="dim2" style="font-size:11.5px">· 第 '+x.tries+' 个</span>':'';
  var elHtml=fmtElapsed(c.el);
  var tokHtml;
  if(x.est_tok>0){
    tokHtml='<span data-lv="tok">≈'+fmtTok(c.tok)+'</span> '+
      '<span class="dim2" style="font-size:11px" data-lv="spd">'+Math.round(c.speed)+' tok/s</span>';
  }else{
    tokHtml='<span class="dim2" title="'+(x.stream?"刚接入，上游还没吐字":"非流式请求，跑完才拿得到用量")+'">—</span>';
  }
  var tinCell='<td class="num tokio"><span class="dim2" title="输入用量上游跑完才报，进行中不估算">—</span></td>';
  var cacheCell='<td class="num tokio"><span class="dim2">—</span></td>';
  var totCell='<td class="num"><span class="dim2">—</span></td>';
  var resCell='<td><span class="tag livetag">'+okTag+'</span>'+badge+
    (mode==="main"?' <button class="btn sm danger" data-act="livecut" data-lid="'+esc(x.id)+'" title="切断这次调用：网关立刻停上游，客户端收到干净的错误；这是人叫停，不算模型失败">切断</button>':'')+'</td>';
  // 进行中的行还没有原始回复（调用落账时才存盘）：显示破折号，说清「结束后才能看」
  var rawCell='<td><span class="dim2" title="原始回复在调用结束后才能看">—</span></td>';
  var elCell='<td class="num dim2" data-lv="el">'+elHtml+'</td>';
  var tokCellHtml='<td class="num tokio">'+tokHtml+'</td>';
  var cols;
  if(mode==="main"){
    cols='<td class="dim2" style="white-space:nowrap">'+esc(tm)+'</td><td>'+esc(x.group||"—")+'</td>'+
      sessCell(x)+'<td class="mono">'+esc(x.member||"—")+'</td>'+resCell+elCell+tinCell+tokCellHtml+cacheCell+totCell+rawCell;
  }else if(mode==="sess"){
    cols='<td class="dim2" style="white-space:nowrap">'+esc(tm)+'</td><td>'+esc(x.group||"—")+'</td>'+
      '<td class="mono">'+esc(x.member||"—")+'</td>'+resCell+elCell+tinCell+tokCellHtml+cacheCell+totCell+rawCell;
  }else{ // member 弹层：第三列和完成态一致，是会话格（点得进会话历史）
    cols='<td class="dim2" style="white-space:nowrap">'+esc(tm)+'</td><td>'+esc(x.group||"—")+'</td>'+
      sessCell(x)+resCell+elCell+tinCell+tokCellHtml+cacheCell+totCell+rawCell;
  }
  var h='<tr class="logrow live'+(canopen?" canopen":"")+(open?" open":"")+'" data-live-id="'+esc(x.id)+'"'+
    (canopen?' data-act="liveopen" data-lid="'+esc(x.id)+'" title="点开看这一次内部过了哪些模型、为什么换人"':'')+'>'+
    cols+'</tr>';
  if(open && canopen) h+=attemptsRow(x);
  return h;
}
var Live = {
  rows:[], nowMs:0, skew:0, ids:"", started:false, timer:null, ticker:null, open:{},
  start:function(){
    if(this.started) return; this.started=true;
    var self=this;
    this.ticker=setInterval(function(){ self.tick(); },250);
    this.loop();
  },
  loop:function(){
    var self=this;
    if(this.timer){ clearTimeout(this.timer); this.timer=null; }
    var ms=this.rows.length?1000:2000;   // 有进行中提速到 1 秒，否则 2 秒轻探
    this.timer=setTimeout(function(){ self.fetch(function(){ self.loop(); }); },ms);
  },
  fetch:function(done){
    var relevant=(S.tab==="chains")||!!S.mhist;
    if(document.hidden||!relevant){ if(done)done(); return; }
    fetch("/_live",{cache:"no-store"}).then(function(r){return r.json();}).then(function(d){
      if(d&&d.ok) Live.apply(d); if(done)done();
    }).catch(function(){ if(done)done(); });
  },
  apply:function(d){
    this.nowMs=d.now_ms||Date.now();
    this.skew=Date.now()-this.nowMs;   // 本地时钟 - 服务器时钟，抹平两边偏差
    var before={};
    this.rows.forEach(function(x){ before[x.id]=1; });
    this.rows=d.live||[];
    var sig=this.rows.map(function(x){return x.id;}).join(",");
    // 有请求刚跑完：它在 _live 里没了，但完成记录要等 5 秒轮询的 _state 才有。
    // 这中间那行会凭空消失一下，看着像丢了。这里立刻拉一次状态补上，做到「原地变完成态」。
    var gone=false, alive={};
    this.rows.forEach(function(x){ alive[x.id]=1; });
    // 只有「行没了」才值得补一次完成态；新出现一行 reconcile 自己就会画出来，不用拉 _state
    Object.keys(before).forEach(function(id){ if(!alive[id]){ gone=true; delete Live.open[id]; } });
    if(gone){
      if(S.mhist) mhistFetch();      // 弹窗里的进行中行跑完，也要马上变成完成态
      else renderIfIdle();           // 主表：立刻拉一次 _state，把完成记录补上
    }
    // 只有「行的结构」变了（新增/结束/换人/开始吐字/展开）才重建 tbody；
    // 单纯 est_tok 涨几个字交给 tick 就地改文本，不整块 innerHTML——
    // 那会把用户展开的明细、正在选中的文字每 250ms 冲一次，也白烧 CPU。
    var structSig=this.rows.map(function(x){return Live.sigOf(x);}).join(",");
    if(structSig!==this._sig){
      this._sig=structSig; this.ids=sig; this.reconcile();
    }else this.tick();
    this.badge();
  },
  // 卡片收起时也要看见"正有几个在跑"。徽标只在每次 /_live 回来时更新一次，
  // 不放进 250ms 的 tick——那会让空闲时也每 250ms 查一次 DOM。
  badge:function(){
    var b=document.querySelector('[data-lv="livecnt"]'); if(!b) return;
    if(this.rows.length){
      b.style.display=""; b.textContent="🔴 "+this.rows.length+" 个进行中";
    }else b.style.display="none";
  },
  serverNow:function(){ return Date.now()-this.skew; },
  // 耗时按服务器时钟走；tok 用「全程平均速度」在最近一次后端数上外推，
  // 外推最多一个轮询周期（≤1s），免得离线久了把数字越吹越高。
  // 注意：这个 speed 是进行中请求的进度指示（已吐的字 ÷ 已耗时），
  // 和成员徽标的「按 200 token 折算」口径不同，不参与快慢比较。
  calc:function(x){
    var now=this.serverNow();
    var el=Math.max(0.1,(now-(x.started_ms||now))/1000);
    var t=x.est_tok||0;
    var elA=Math.max(0.5,(this.nowMs-(x.started_ms||this.nowMs))/1000);
    var speed=t>0? t/elA : 0;
    var dt=this.nowMs? Math.min(1000,Math.max(0, now-this.nowMs)) : 0;
    var tok=t + (speed>0? speed*dt/1000 : 0);
    return {el:el, tok:tok, speed:speed};
  },
  reconcile:function(){
    var busy=(typeof busyNow==="function")&&busyNow();
    if(S.tab==="chains" && !busy && typeof Zones!=="undefined") Zones.update("logcard");
    if(S.mhist) mhistRefresh();
    this.fill(); this.tick();
  },
  scopes:function(){
    var out=[], a=document.querySelector('#view [data-live="1"]'), b=document.querySelector('#mask [data-live="1"]');
    if(a) out.push(a); if(b) out.push(b); return out;
  },
  filterFor:function(mode,key){
    if(mode==="main") return this.rows;
    if(mode==="sess") return this.rows.filter(function(x){ return (x.sess||"")===key; });
    var want=dispName(key);
    return this.rows.filter(function(x){ return (x.member||"")===want || (x.member||"")===key; });
  },
  // 行的「结构」签名：id 之外还要看这些会改变格子内容的字段（有没有 token 了、
  // 等待中还是流式、换了第几个成员、有没有展开）。纯数字（秒数/tok/speed）变不重绘，
  // 交给 tick 只改文字——不然每 250 毫秒整块重写一次 tbody，展开的手风琴都会被抖掉。
  sigOf:function(x){
    return x.id+"|"+(x.est_tok>0?1:0)+"|"+(x.stream?1:0)+"|"+(x.phase||"")+"|"+(x.tries||0)+
      "|"+(x.member||"")+"|"+(this.open[x.id]?1:0);
  },
  fill:function(){
    var self=this;
    this.scopes().forEach(function(tb){
      var mode=tb.getAttribute("data-lvmode")||"main";
      var key=tb.getAttribute("data-lvkey")||"";
      var list=self.filterFor(mode,key);
      var sig=list.map(function(x){return self.sigOf(x);}).join(",");
      if(tb.getAttribute("data-sig")===sig) return;
      tb.setAttribute("data-sig",sig);
      tb.innerHTML=list.map(function(x){return liveRowHtml(x,mode);}).join("");
    });
  },
  tick:function(){
    if(!this.rows.length) return;   // 没进行中就不烧 CPU：这一秒 4 次空转没必要
    this.fill();
    var self=this;
    this.rows.forEach(function(x){
      var c=self.calc(x);
      [].forEach.call(document.querySelectorAll('[data-live-id="'+x.id+'"]'),function(tr){
        var el=tr.querySelector('[data-lv="el"]'); if(el) el.textContent=fmtElapsed(c.el);
        var tk=tr.querySelector('[data-lv="tok"]'); if(tk && x.est_tok>0) tk.textContent="≈"+fmtTok(c.tok);
        var sp=tr.querySelector('[data-lv="spd"]'); if(sp) sp.textContent=Math.round(c.speed)+" tok/s";
      });
    });
  }
};
function ago(ts){
  var s=Math.max(0, Math.floor(Date.now()/1000-ts));
  if(s<60) return "刚刚";
  if(s<3600) return Math.floor(s/60)+" 分钟前";
  if(s<86400) return Math.floor(s/3600)+" 小时前";
  return Math.floor(s/86400)+" 天前";
}
function healthTag(m, g){
  // 避让：只是暂时让开（同一把 key 在别处被用了），不是故障，几秒后就回来。
  // 必须单独一档——判成红色「冷却」夸大了，判成绿色「可用」是骗人：
  // 灯是绿的、门是锁的，人就会问「明明还有一个可用，怎么全挂了」
  if(m.left>0 && m.avoid){
    // 避让结束≠满血复活：抖动避让几秒一过，往往紧接着还有一段降权（排到队尾）。
    // 提示不能写"照常参与"，否则人会以为第 6 秒就跟没出过事一样。
    return '<span class="tag warn" data-coolleft="'+m.left+'" data-coolword="暂让" title="'+
           esc(m.last||"")+'；只是暂时让开，不是故障，'+m.left+' 秒后能再用，但可能先排到队尾">暂让 '+m.left+' 秒</span>';
  }
  if(m.left>0){
    var thaw=new Date(Date.now()+m.left*1000);
    var hh=("0"+thaw.getHours()).slice(-2)+":"+("0"+thaw.getMinutes()).slice(-2);
    // 和下面的每秒倒计时用同一套格式（X 分 Y 秒），不然初次渲染是「3 分钟」，
    // 一秒后突然变成「2 分 59 秒」，格式跳一下
    var txt = m.left>=60 ? "冷却 "+Math.floor(m.left/60)+" 分 "+(m.left%60)+" 秒" : "冷却 "+m.left+" 秒";
    var clearBtn = (m.id && g) ? '<button class="cool-clear" data-act="clear-cooldown" data-group="'+esc(g)+'" data-member="'+esc(m.id)+'" title="立刻解除冷却，不用等倒计时、也不用先测一发；上游还没好的话下次失败会重新冷却">取消冷却</button>' : '';
    return '<span class="tag bad" data-coolleft="'+m.left+'" title="'+esc(m.last||"")+
           '；预计 '+hh+' 自动解冻（点「取消冷却」立刻解除；点「测试」测通了也会提前解除）">'+txt+'</span>'+clearBtn;
  }
  // 降权：刚抖过一次，不记故障，但短时间排到队尾。
  // 这里必须单独占一档、并且覆盖整个 demote 窗口（默认 60 秒）：
  // 只画「避让 5 秒」的话，5 秒一到、ok_at 还是 0 的成员会立刻掉回
  // 「未测试」，看起来就像几个模型自己在黄/灰之间左右跳。
  // 现在从避让结束后接上黄灯「降权」，到点才回正常状态，中间不再变色。
  if(m.demote>0){
    var tip=(m.last||"上游没给原因")+"；不记故障，排到队尾 "+m.demote+" 秒，照样能用";
    if(m.ok_at) tip="上次成功："+ago(m.ok_at)+"；"+tip;
    return '<span class="tag warn" data-coolleft="'+m.demote+'" data-coolword="排队尾" title="'+
           esc(tip)+'">排队尾 '+m.demote+' 秒</span>';
  }
  if(m.fails>0) return '<span class="tag warn" title="'+esc(m.last||"")+'">刚才失败·观察中</span>';
  // 一次都没跑过就标"正常"，等于骗人：用户会以为已经验证过了。
  if(!m.ok_at) return '<span class="tag plain" title="还没真正请求过这个模型">未测试</span>';
  // 走到这儿：没在冷却、没被降权、也没失败过，才是真·可用
  var tip="上次成功："+ago(m.ok_at);
  return '<span class="tag ok" title="'+esc(tip)+'">可用</span>';
}
/* 顶部统计卡：数字是运行态（来自轮询），不跟配置草稿走，所以一直显示 */
function statsHtml(){
  var st=S.state;
  if(!st) return "";
  var s=st.stats, rate=(s.ok+s.fail)?Math.round(s.ok*100/(s.ok+s.fail)):0;
  return '<div class="stats" data-oc="总体情况">'+
    '<div class="stat"><b>'+s.chains+'</b><span>路由组</span><div class="sub">'+s.members+' 个成员'+
      (s.disabled?' · '+s.disabled+' 个停用':'')+'</div></div>'+
    '<div class="stat"><b>'+s.cooling+'</b><span>冷却中</span><div class="sub">'+(s.untested?s.untested+" 个还没测过":"都跑过了")+'</div></div>'+
    '<div class="stat"><b>'+s.ok+'</b><span>成功</span><div class="sub">本次启动以来</div></div>'+
    '<div class="stat"><b>'+(s.ok+s.fail?rate+"%":"—")+'</b><span>成功率</span><div class="sub">'+(s.ok+s.fail?"失败 "+s.fail+" 次":"还没有请求")+'</div></div>'+
  '</div>';
}

/* 还没有任何组的空态：三步引导（加供应商 → 建组 → 复制地址） */
function emptyGuideHtml(){
  return '<div class="card" data-oc="还没开始"><div class="empty">还没有路由组。跟着下面三步走，一分钟就能用起来：<br><br>'+
     '<div style="text-align:left;max-width:560px;margin:0 auto">'+
     '<b>① 添加供应商</b>　去「供应商」页，填上游的地址和密钥（就是给你提供模型的那家）。'+
     '点「拉取模型」能直接把它家的模型列表抓回来。<br><br>'+
     '<b>② 建路由组</b>　在下面新建一个组，把刚加的模型拖进去。'+
     '排在越前面的越先用，挂了自动换下一个。<br><br>'+
     '<b>③ 复制地址到客户端</b>　客户端里接口地址填本页最下面那个 <code>/v1</code> 地址，'+
     '模型名填路由组的名字（名字随便起，客户端写哪个就用哪个组）。'+
     '接口口令留空就不用填。<br><br></div>'+
     '<button class="btn primary" data-act="tab" data-tab="providers">先去添加供应商</button>'+
     '　<button class="btn" data-act="add-chain">直接建路由组</button></div></div>';
}

/* 临时置顶提示：不写进配置，也不改顺序，只是"接下来这段时间先试它"。
   不显眼地摆出来，人会忘了自己置顶过，然后奇怪为什么老是这一家。 */
function pinsHtml(){
  var st=S.state, h="";
  if(!st) return h;
  var pn=st.pins||{};
  Object.keys(pn).forEach(function(g){
    var dead=pn[g].active===false;
    var tail=dead
      ? (' 已经不起作用了（'+esc(pn[g].why||"成员不可用")+'），还剩 '+dur(pn[g].left)+'，到点自动消失。')
      : ('，还剩 '+dur(pn[g].left)+'，到点自动恢复。');
    h+='<div class="note '+(dead?"warn":"pin")+'" style="margin-bottom:14px"><span>组「'+esc(g)+'」临时置顶 <code>'+esc(dispName(pn[g].member))+'</code>'+
       tail+'<a href="#" data-act="unpin" data-group="'+esc(g)+'">现在取消</a></span></div>';
  });
  return h;
}

/* 最近调用：整块做成可折叠卡片（默认收起），省得把配组页面撑很长。
   展开状态托管在 S.logOpenCard——5 秒轮询会重建 DOM，原生 details 不托管就会自己收回去。 */
function logCardHtml(){
  var lp=logPageState();
  var h='<div class="card" data-oc="最近调用"><details id="logbox"'+logOpenAttr()+'><summary class="card-h" style="cursor:pointer">'+
     '<b>最近调用</b>'+
     // 卡片默认收起：收起时也得看得见「正在跑」，不然要展开才知道有没有请求。
     // 这枚徽标由 Live.badge 在每次 /_live 回来后就地更新，不参与整块重建。
     '<span class="tag livetag" data-lv="livecnt" style="margin-left:8px;'+
       (Live.rows.length?'':'display:none')+'">'+
       (Live.rows.length?"🔴 "+Live.rows.length+" 个进行中":'')+'</span>'+
     '<span class="grow"></span>'+
     '<span class="dim2" style="font-size:11.5px" title="记录会存到 calls.jsonl，重启也在；'+
       '最多保留最近 '+CALLS_KEEP+' 条，更早的自动丢掉">共 '+logsAll().length+' 条</span></summary>'+
     '<div class="card-h"><span class="grow"></span>'+
     '<label class="dim2" style="font-size:11.5px;display:flex;align-items:center;gap:6px">每页'+
       '<select class="inp pgsize">'+
         LOG_SIZES.map(function(n){
           return '<option value="'+n+'"'+(n===lp.size?' selected':'')+'>'+
             (n?n+" 条":"全部")+'</option>';
         }).join('')+
       '</select></label></div>';
  h+='<div class="tw"><table><tr><th>时间</th><th>组</th><th>会话</th>'+
     '<th>最终用的模型</th><th>结果</th><th class="num">耗时</th>'+
     '<th class="num tokio" title="这次请求发给上游的输入 token（上游报的，不估算；含缓存命中的部分）">输入</th>'+
     '<th class="num tokio" title="这次请求上游吐出的输出 token（含思考）">输出</th>'+
     '<th class="num tokio" title="这次输入里有多少 token 是从上游缓存读的（上游报的，不估算）">缓存</th>'+
     '<th class="num" title="这次请求一共花了多少 token（上游报的合计；没报就按输入+输出算）">合计</th>'+
     '<th>原始回复</th></tr>';
  // 进行中的调用单独装一个 tbody：后端每 1~2 秒推一次，只重绘这一块，
  // 已完成的行（走 5 秒轮询、参与分页）不受影响。位置固定在表头下面、永不翻页。
  h+='<tbody data-live="1" data-lvmode="main"></tbody>';
  if(!lp.rows.length && !Live.rows.length) h+='<tr><td colspan="11" class="dim" style="padding:16px 12px">还没有调用</td></tr>';
  lp.rows.forEach(function(x,ri){
    var okk=(x.ok===true)||(x.ok==null&&(x.result==="成功"||x.result==="成功（已裁剪重试）"));
    var m=logMeta(x);
    var tk=tokOf(x);
    // 输出这一格有时是估的（上游没报、我们按字数推的），单独标「≈」，
    // 别让人拿估算值去算钱
    var estOut=!!(x.est && x.tout==null);
    var open = S.logOpen && S.logOpen[logKey(x)];
    h+='<tr class="logrow'+(m.canopen?" canopen":"")+(open?" open":"")+'"'+
       (m.canopen?' data-act="logopen" data-row="'+ri+'" title="点开看这一次内部过了哪些模型、为什么换人"':'')+'>'+
       '<td class="dim2" style="white-space:nowrap">'+esc(logWhen(x))+'</td><td>'+esc(x.group)+'</td>'+
       sessCell(x)+'<td class="mono">'+esc(x.member||"—")+'</td>'+
       '<td><span class="tag '+(okk?"ok":"bad")+'">'+esc(x.result)+'</span>'+
         (m.badge?' <span class="dim2" style="font-size:11.5px">'+m.badge+'</span>':'')+'</td>'+
       '<td class="num dim2">'+fmtMs(x.ms)+'</td>'+
       tokCell(tk&&tk.tin,"tokio",x,"输入")+
       tokCell(tk&&tk.tout,"tokio",x,"输出",estOut)+
       tokCell(tk&&tk.cache,"tokio",x,"缓存命中",false,tokCacheWhy(x))+
       tokCell(tk&&tk.tot,"tot",x,"合计")+
       rawBtnHtml(x)+
       '</tr>';
    if(open) h+=attemptsRow(x);
  });
  // 分页条放到折叠区里，收起时整个表（含分页）都不占地方
  h+='</table></div>'+pagerHtml(lp)+'</details></div>';
  return h;
}

/* 「怎么接进客户端」：一次性配置说明，放页面最底下 */
function connectHtml(){
  var st=S.state;
  if(!st) return "";
  var h='<div class="card" data-oc="怎么接进客户端"><div class="card-h"><b>怎么接进客户端</b></div><div class="card-b">'+
     '<div class="field"><label>接口地址（OpenAI 兼容）</label>'+
       '<div style="display:flex;gap:8px"><input class="inp mono" readonly value="http://127.0.0.1:'+st.port+'/v1">'+
       '<button class="btn" data-act="copy" data-text="http://127.0.0.1:'+st.port+'/v1">复制</button></div>'+
       '<div class="hint">模型名填 <code>'+esc(S.cfg.default_chain||(S.cfg.chains&&Object.keys(S.cfg.chains)[0])||"组名")+'</code>，就是组名本身，不加前缀；也可以用你在「别名」里起的名字。</div></div>'+
     '<div class="field"><label>接口地址（Anthropic 兼容）</label>'+
       '<div style="display:flex;gap:8px"><input class="inp mono" readonly value="http://127.0.0.1:'+st.port+'/v1/messages">'+
       '<button class="btn" data-act="copy" data-text="http://127.0.0.1:'+st.port+'/v1/messages">复制</button></div>'+
       '<div class="hint">用 Anthropic Messages 协议接的客户端（Claude Code、cch 之类）填这个。两种协议模型名完全一样，换协议只是换说话方式，不影响路由和冷却。</div></div>'+
     '<div class="field"><label>接口口令（api_key）</label>'+
       '<div style="display:flex;gap:8px">'+
       '<input class="inp mono" id="lkshow" readonly type="text" value="'+esc(S.cfg.listen_key_mask||"")+'" data-mask="'+(S.cfg.listen_key_set?"1":"")+'" data-maskv="'+esc(S.cfg.listen_key_mask||"")+'" '+
         'placeholder="'+(S.cfg.listen_key_set?"":"没设口令，客户端 api_key 随便填")+'">'+
       (S.cfg.listen_key_set?'<button class="btn" data-act="eye" data-name="_listen" title="点一下显示完整口令明文，再点藏回掩码">显示</button>'+
         '<button class="btn" data-act="copy-key" title="把完整口令复制到剪贴板，粘贴到客户端的 api_key 里">复制</button>'
        :'<button class="btn" data-act="goto" data-tab="settings" title="去「运行参数」里设一个口令">去设置</button>')+
       '</div>'+
       '<div class="hint">客户端请求头带 <code>Authorization: Bearer 口令</code>。口令在「运行参数」里改。'+
         (S.cfg.listen_key_auto?'<b style="color:#b45309">这串口令是程序首次启动时自动生成的</b>——怕你不知道它从哪来的。'
           +'<br>':'')+
         (S.cfg.listen_key_set?"":"留空＝不校验，局域网里谁都能调；要校验就设一个，首次启动没设的话程序会自动生成随机的。")+'</div></div>'+
     '</div></div>';
  return h;
}

/* ---------------- 路由组 ---------------- */
/* 成员行（可独立更新的分区）：组卡片里的行列表，健康/速度/置顶徽标都在这 */
/* 子组那一行：长得跟普通成员一样（能拖、能置顶），多一个「子组」标记。
   子组本身不参与冷却/测速/健康，所以不挂健康/速度；测速按钮只提示不发请求。 */
function subRowHtml(g, m, i, pins){
  var c=S.cfg;
  var sub=m.slice(1);                       // @子组 指向的组名
  var exist=!!(c.chains&&c.chains[sub]);
  var pn=(pins[g]&&pins[g].member===m)?pins[g]:null;   // 子组的置顶按原始 "@xxx" 串存
  var pinTxt=pn?("置顶 · 剩 "+dur(pn.left)+(pn.active===false?"（未生效）":"")):"";
  return '<div class="mem'+(exist?"":" off")+'" data-pinrow="1" data-subrow="1" data-group="'+esc(g)+'" data-member="'+esc(m)+'" data-i="'+i+'">'+
    '<span class="grip" data-act="grip" title="按住这里上下拖调整顺序（和普通成员一样，点保存才生效）" aria-label="拖动排序 子组 '+esc(sub)+'">⋮⋮</span>'+
    '<span class="idx">'+(i+1)+'</span>'+
    '<span class="name" data-act="goto-group" data-target="'+esc(sub)+'" title="点击跳到组「'+esc(sub)+'」的卡片">'+esc(sub)+(exist?'':' <span class="tag bad">组不存在</span>')+'</span>'+
    '<span class="tag brand" title="子组占这一格：调用时展开成那个组当前的成员链，按那个组的顺序逐个试。冷却/速度/健康都记在展开后的真实成员上">子组</span>'+
    (exist?subConcurHtml(sub):'')+
    '<span class="tag brand ptag" title="只影响新的请求，不动配置里的顺序"'+(pn?'':' style="display:none"')+'>'+esc(pinTxt)+'</span>'+
    '<span class="ops">'+
      '<button class="btn op" title="子组那一格不单独测，直接按独立组测它指向的组" data-act="test-one" data-group="'+esc(g)+'" data-member="'+esc(m)+'" aria-label="测试子组 '+esc(sub)+'">测试</button>'+
      '<button class="btn op" title="子组不测速，速度看成员" data-act="speed" data-group="'+esc(g)+'" data-member="'+esc(m)+'" aria-label="测速提示 子组 '+esc(sub)+'">测速</button>'+
      '<button class="btn op pbtn'+(pn?" pinon":"")+'" title="'+(pn?"取消置顶：恢复配置里原来的顺序":"临时置顶：接下来的一段时间，新请求都会先试这一格，到点自动恢复。只影响请求顺序，不改配置")+'" data-act="pin" data-group="'+esc(g)+'" data-i="'+i+'" aria-label="'+(pn?"取消置顶 ":"临时置顶 ")+'子组 '+esc(sub)+'">'+(pn?"取消置顶":"置顶")+'</button>'+
      '<button class="btn op danger-gap" title="只删掉这一格引用：组「'+esc(g)+'」不再从这格调它；子组「'+esc(sub)+'」本身原样保留" data-act="del-member" data-group="'+esc(g)+'" data-i="'+i+'" aria-label="删除子组引用 '+esc(m)+'">删除</button>'+
    '</span></div>';
}
/* 从某个组出发、顺着子组引用能到达的所有组名（含嵌套） */
function reachGroups(from){
  var c=S.cfg, out={}, st=[from];
  while(st.length){
    var x=st.pop();
    ((c.chains||{})[x]||[]).forEach(function(m){
      if(m.charAt(0)==="@"&&m.slice(1)&&!out[m.slice(1)]){ out[m.slice(1)]=1; st.push(m.slice(1)); }
    });
  }
  return out;
}
/* 能加进本组当子组的组：已是独立组、不是本组、本组还没引用它、加上它不会成环 */
function subCandidates(g){
  var c=S.cfg, out=[];
  Object.keys(c.chains||{}).forEach(function(x){
    if(x===g) return;
    var ms=(c.chains[g]||[]);
    for(var j=0;j<ms.length;j++) if(ms[j]==="@"+x) return;
    if(reachGroups(x)[g]) return;
    out.push(x);
  });
  return out;
}
function subOpts(g){
  var cands=subCandidates(g);
  if(!cands.length) return '<option value="">（没有可以加进来当子组的组）</option>';
  return cands.map(function(x){ return '<option value="'+esc(x)+'">'+esc(x)+'</option>'; }).join("");
}
/* ---------------- Item 457 v3：组卡片结构件 ---------------- */
/* 暴露给下游没有：缺键按 true（和后端 group_exposed 同一口径），只有明确 false 才关 */
function exposeOf(g){
  var gi=S.cfg&&S.cfg.system_inject_by_chain&&S.cfg.system_inject_by_chain[g];
  if(!gi||typeof gi!=="object") return true;
  if(!("expose" in gi)) return true;
  return !!gi.expose;
}
/* 均衡负载没有：缺键按 false（和后端 group_balance 同一口径），只有明确 true 才开 */
function balanceOf(g){
  var gi=S.cfg&&S.cfg.system_inject_by_chain&&S.cfg.system_inject_by_chain[g];
  if(!gi||typeof gi!=="object") return false;
  if(!("balance" in gi)) return false;
  return !!gi.balance;
}
/* 暴露状态胶囊：全页只这一个位置摆开关（点它就跳到「基本」段打开） */
function exposePillHtml(g){
  var on=exposeOf(g);
  return '<span class="expstat'+(on?"":" off")+'" data-expstat data-act="expjump" data-group="'+esc(g)+'" '+
    'title="'+(on?"下游拉模型列表时看得见这一组。点一下跳到「基本」段改这个开关"
                :"下游拉模型列表时看不见这一组（按名字照样能调）。点一下跳到「基本」段改这个开关")+'">'+
    '<i class="dot"></i><span>'+(on?"下游可见":"下游看不见")+'</span></span>';
}
/* 暴露开关一拨，就地更新胶囊和黄色提醒条，不整页重绘 */
function syncExpUI(g){
  var card=document.querySelector('[data-grpcard="'+CSS.escape(g)+'"]');
  if(!card) return;
  var on=exposeOf(g);
  var pill=card.querySelector("[data-expstat]");
  if(pill){
    pill.classList.toggle("off",!on);
    pill.querySelector("span").textContent=on?"下游可见":"下游看不见";
    pill.title=on?"下游拉模型列表时看得见这一组。点一下跳到「基本」段改这个开关"
                 :"下游拉模型列表时看不见这一组（按名字照样能调）。点一下跳到「基本」段改这个开关";
  }
  var warn=card.querySelector("[data-expwarn]");
  if(warn) warn.style.display=on?"none":"";
}
/* 组头健康汇总：这一组现在几个正常、几个冷却、几个停用（数据来自轮询，没有就不画） */
function groupHealthHtml(g){
  var gg=null, gs=(S.state&&S.state.groups)||[];
  for(var i=0;i<gs.length;i++) if(gs[i].name===g){ gg=gs[i]; break; }
  if(!gg||!gg.members) return "";
  var cool=0, ok=0;
  gg.members.forEach(function(m){
    if(m.disabled) return;
    if(m.left>0) cool++; else if(m.ok_at) ok++;
  });
  var h="";
  if(ok) h+='<span class="tag ok">'+ok+' 正常</span>';
  if(cool) h+='<span class="tag bad">'+cool+' 冷却</span>';
  var off=offOf(g).length;
  if(off) h+='<span class="tag plain">'+off+' 停用</span>';
  return h;
}
/* 这组现在什么样：占位 / 停用 / 最快速度 / 暴露状态。真实成员数直接数轮询里展开好的
   members（子组已展开），state 还没到就先显示占位数 */
function groupSummaryHtml(g){
  var slots=((S.cfg.chains||{})[g]||[]).length, off=offOf(g).length;
  var gg=null, gs=(S.state&&S.state.groups)||[];
  for(var i=0;i<gs.length;i++) if(gs[i].name===g){ gg=gs[i]; break; }
  var real=slots, fastest=null;
  if(gg&&gg.members){
    real=0;
    gg.members.forEach(function(m){
      if(m.disabled) return;
      real++;
      var p=speedOf(m.display||m.id);
      if(p&&spdHas(p)&&(!fastest||p.tps>fastest.tps)) fastest=p;
    });
  }
  function cell(v, l){ return '<div class="cell"><b>'+v+'</b><span>'+l+'</span></div>'; }
  return '<div class="sumstrip" data-sumstrip style="margin-top:12px">'+
    cell(real+(real!==slots?'<span style="font-size:11px;color:var(--dim2);font-weight:400"> / 占 '+slots+' 格</span>':""), "占位成员")+
    cell(off||0, "停用")+
    cell(fastest?spdShownText(fastest):"—", "最快速度")+
    cell(exposeOf(g)?"可见":"不可见", "暴露")+
    "</div>";
}
/* 「未保存的改动」按处数算：当前配置对上次落盘的副本逐叶子对比。分段切走的脏字段不在
   当前 DOM 里，必须全局数，不能数输入框 */
function diffCount(a, b){
  if(a===b) return 0;
  if(Array.isArray(a)||Array.isArray(b))
    return JSON.stringify(a)===JSON.stringify(b)?0:1;
  if(a===null||b===null||typeof a!=="object"||typeof b!=="object") return 1;
  var keys={}, n=0;
  Object.keys(a).forEach(function(k){ keys[k]=1; });
  Object.keys(b).forEach(function(k){ keys[k]=1; });
  Object.keys(keys).forEach(function(k){ n+=diffCount(a[k], b[k]); });
  return n;
}
function dirtyCount(){ return S.baseCfg?diffCount(S.baseCfg, S.cfg):0; }
/* 「加入子组」候选：全部组都列出来，不能选的置灰并写原因。
   self＝本组自己；dup＝本组已经引用；cycle＝加进来会成环 */
function subPickList(g){
  var ms=((S.cfg.chains||{})[g]||[]), out=[];
  Object.keys(S.cfg.chains||{}).forEach(function(x){
    var reason="", i;
    if(x===g) reason="本组自己，不能选";
    else{
      for(i=0;i<ms.length;i++) if(ms[i]==="@"+x){ reason="本组已经引用了它"; break; }
      if(!reason&&reachGroups(x)[g]) reason="加进来会成环，不能选";
    }
    var n=((S.cfg.chains[x])||[]).length;
    out.push({name:x, ok:!reason, reason:reason, meta:n+" 个成员"+(reason?"":" · 可加")});
  });
  return out;
}
function sdropRefresh(g, open){
  var wrap=document.querySelector('[data-subpick="'+CSS.escape(g)+'"]');
  if(!wrap) return;
  var panel=wrap.querySelector("[data-suddrop]");
  var inp=wrap.querySelector("[data-sudin]");
  if(!panel||!inp) return;
  if(open===undefined) open=!panel.hidden;
  var q=(inp.value||"").trim().toLowerCase();
  var items=subPickList(g).filter(function(x){
    return !q||x.name.toLowerCase().indexOf(q)>=0;
  });
  if(!items.length){
    panel.innerHTML='<div class="mh">'+(q?("没有匹配「"+esc(q)+"」的组"):"没有别的组可以当子组")+'</div>';
  }else{
    panel.innerHTML='<div class="mhead">可以收进本组的组 · 已引用的和会成环的自动排除'+
      '<span style="flex:1"></span><span>↑↓ 选 · Enter 加 · Esc 关</span></div>'+
      items.map(function(x){
        return '<div class="mi'+(x.ok?"":" taken")+'" data-sval="'+esc(x.name)+'" '+
          'title="'+esc(x.ok?"点一下就收进本组":x.reason)+'">'+
          '<span>'+esc(x.name)+'</span><span class="meta">'+esc(x.meta)+'</span></div>';
      }).join("");
  }
  panel.hidden=!open;
  if(open) sdropPlace(wrap);
}
/* 自绘下拉面板的摆放：模型选择与「加入子组」共用这一套语义。
   面板用 fixed 定位摆到输入框旁边——卡片有 overflow:hidden（裁圆角），
   absolute 面板超出卡片就被剪掉；fixed 挂在视口层，谁也裁不到。
   下方空间不够就向上弹，高度按实际可用空间收着（90~232px）。 */
function placeDropdown(panel, inp){
  if(!panel || !inp || panel.hidden) return;
  var r=inp.getBoundingClientRect();
  panel.style.position="fixed";
  panel.style.left=r.left+"px";
  panel.style.width=r.width+"px";
  var below=window.innerHeight-r.bottom-10;
  if(below>=90 || r.top<160){          // 下方放得下（或上方更挤）：向下弹
    panel.style.top=(r.bottom+4)+"px";
    panel.style.bottom="auto";
    panel.style.maxHeight=Math.max(90, Math.min(232, below))+"px";
  }else{                               // 向上弹
    panel.style.top="auto";
    panel.style.bottom=(window.innerHeight-r.top+4)+"px";
    panel.style.maxHeight=Math.max(90, Math.min(232, r.top-12))+"px";
  }
}
function sdropPlace(wrap){
  var panel=wrap.querySelector("[data-suddrop]");
  var inp=wrap.querySelector("[data-sudin]");
  if(!panel||!inp) return;
  placeDropdown(panel, inp);
}
/* 把选中的组收成子组（占一格，调用时展开成它当前的成员） */
function subPickAddBy(g, name){
  var hit=null, why="";
  subPickList(g).forEach(function(x){ if(x.name===name){ if(x.ok) hit=x; else why=x.reason; } });
  if(!hit){
    toast(why?("「"+name+"」"+why+"（已引用 / 本组 / 会成环的都不能加）"):"组「"+name+"」不能加","bad");
    return;
  }
  var c=S.cfg;
  if(c.chains[g].indexOf("@"+name)<0) c.chains[g].push("@"+name);
  var wrap=document.querySelector('[data-subpick="'+CSS.escape(g)+'"]');
  var inp=wrap&&wrap.querySelector("[data-sudin]");
  if(inp) inp.value="";
  touch(); render();
  toast("已加入子组「"+name+"」·点保存后生效","ok");
}
function subPickAdd(g){
  var wrap=document.querySelector('[data-subpick="'+CSS.escape(g)+'"]');
  var inp=wrap&&wrap.querySelector("[data-sudin]");
  var v=inp?(inp.value||"").trim():"";
  if(!v){
    toast("先搜一个组名：候选一直在，点输入框就能挑","bad");
    if(inp) inp.focus();
    return;
  }
  subPickAddBy(g, v);
}
/* 成员行「这格设置」的值：空 = 跟全局走 */
function tmRequestOf(pid){ var t=((S.cfg.timeout_by_member||{})[pid]||{}).request; return Number(t)>0?Number(t):""; }
function cdMemberOf(pid){ var v=(S.cfg.cooldown_by_member||{})[pid]; return typeof v==="number"?v:""; }
function rtMemberOf(pid){ var v=(S.cfg.retry_by_member||{})[pid]; return typeof v==="number"?v:""; }
function memdetHtml(g, m){
  var c=S.cfg;
  var on=S.memdet[g+"|"+m];
  var tm=tmRequestOf(m), cd=cdMemberOf(m), rt=rtMemberOf(m);
  var gt=Number(c.request_timeout)||360;
  function row(name, val, unit, ph, hint, field){
    return '<div class="field"><label>'+name+'</label><div class="numwrap">'+
      '<input class="inp" type="number" data-memdet="'+field+'" data-group="'+esc(g)+'" data-member="'+esc(m)+'" '+
      'value="'+esc(val)+'" placeholder="'+esc(ph)+'"><span class="unit">'+unit+'</span></div>'+
      (val!==""&&val!=null?'<button class="btn sm" data-act="memdet-clear" data-group="'+esc(g)+'" data-member="'+esc(m)+'" data-field="'+field+'" style="margin-top:6px">恢复全局</button>':'')+
      '<div class="hint" style="margin-top:3px">'+hint+'</div></div>';
  }
  var h='<div class="memdet'+(on?" on":"")+'">';
  if(on){
    h+='<div class="grid2">';
    h+=row("单次读取超时", tm, "秒", String(gt),
      "这一格流式读取超时；空＝跟全局「单次读取超时」", "request");
    h+=row("这格单独冷却", cd, "秒", "跟全局",
      "这一格失败后的固定冷却（秒），不再按失败次数翻倍；空＝跟全局「各种失败分别歇多久」", "cooldown");
    h+=row("这格原地重试", rt, "次", String(c.inline_retry),
      "这一格抖动时原地重试几次再换人；空＝跟全局「抖动时原地重试次数」", "retry");
    h+='</div>';
  }else{
    h+='<div class="note"><span>这一格可以单独定 <b>超时 / 冷却 / 原地重试</b>，空着就是跟全局走。'+
      '<button class="btn sm" style="margin-left:8px" data-act="memdet" data-group="'+esc(g)+'" data-member="'+esc(m)+'">展开这格设置</button></span></div>';
  }
  h+='</div>';
  return h;
}
function chainRowsHtml(g, hmap){
  var c=S.cfg;
  var off=offOf(g);
  var pins=(S.state&&S.state.pins)||{};
  // 一轮刷新里所有组共用同一份成员索引：以前每组进来都重扫一遍全部成员，N 组就是 N 次
  var hm=hmap||chainHmap();
  var rows=c.chains[g].map(function(m,i){
    // 子组引用（@组名）：单独渲染——不挂健康/速度，测速只提示
    if(m.charAt(0)==="@") return subRowHtml(g,m,i,pins);
    // m 是 pid 串（内部身份证）；给人看一律翻显示名，"供应商不存在"也按 pid 认
    var dn=dispName(m);
    var p=dn.slice(0, dn.indexOf("/")>=0?dn.indexOf("/"):dn.length);
    var bad=dn.indexOf("/")<0 || !c.providers[p];
    var isOff=off.indexOf(m)>=0;
    // 已停用的成员本来就不会被试到，给它挂"置顶"标签只会让人误会
    var pn=(!isOff && pins[g]&&pins[g].member===dn)?pins[g]:null;
    var pinTxt=pn?("置顶 · 剩 "+dur(pn.left)+(pn.active===false?"（未生效）":"")):"";
    return '<div class="mem'+(isOff?" off":"")+'" data-pinrow="1" data-group="'+esc(g)+'" data-member="'+esc(m)+'" data-i="'+i+'">'+
      '<span class="grip" data-act="grip" title="按住这里上下拖，别的行会自动让位，松手落位（要保存才生效）" aria-label="拖动排序 '+esc(dn)+'">⋮⋮</span>'+
      '<span class="idx">'+(i+1)+'</span>'+
      '<span class="name" data-act="member-history" data-member="'+esc(m)+'" title="点开看这个模型的全部调用历史（不受面板保留条数限制，按时间倒序、可翻页）">'+esc(dn)+(bad?' <span class="tag bad">供应商不存在</span>':'')+'</span>'+
      '<span class="tag brand ptag" title="只影响新的请求，不动配置里的顺序"'+(pn?'':' style="display:none"')+'>'+esc(pinTxt)+'</span>'+
      (isOff?'<span class="tag plain" title="保存后不再参与这个组">已停用</span>'
            :(hm[m]?healthTag(hm[m], g)+(hm[m].last&&hm[m].last!=="正常"
                ?'<span class="why" title="'+esc(hm[m].last)+'">'+esc(hm[m].last)+'</span>':''):'') )+
      concurTag(dn)+
      spdHtml(dn)+
      '<span class="ops">'+
        '<button class="btn op" title="单独测这一个：发一个最小请求看通不通（停用的也能测，冷却中的也能测；测通了冷却直接解除）" data-act="test-one" data-group="'+esc(g)+'" data-member="'+esc(m)+'" aria-label="测试 '+esc(dn)+'">测试</button>'+
        '<button class="btn op" '+(isOff?'disabled data-offdis="1" title="已停用的成员不参与请求，测了也不会被试到。先点「启用」再测"':'title="测速：发一个只要 '+esc(String(c.speed_max_tokens||512))+
          ' token 的小请求，量按输出 200 token 折算的平均速度（首字等待也算在里面），所以这是你实际感受到的快慢"')+' data-act="speed" data-group="'+esc(g)+'" data-member="'+esc(m)+'" aria-label="测速 '+esc(dn)+'">测速</button>'+
        '<button class="btn op pbtn'+(pn?" pinon":"")+'" '+(isOff?'disabled title="这个成员已停用，置顶也不会被试到。先点「启用」再置顶"':('title="'+(pn?"取消置顶：恢复配置里原来的顺序":"临时置顶：接下来的一段时间，新请求都会先试它，到点自动恢复。只影响请求顺序，不改配置")+'"'))+' data-act="pin" data-group="'+esc(g)+'" data-i="'+i+'" aria-label="'+(pn?"取消置顶 ":"临时置顶 ")+esc(dn)+'">'+(pn?"取消置顶":"置顶")+'</button>'+
        '<button class="btn op" title="'+(isOff?"重新启用：保存后它会重新参与这个组":"停用：留在组里但不参与请求，保存后生效。想删干净请点右边的「删除」")+'" data-act="toggle-off" data-group="'+esc(g)+'" data-i="'+i+'" aria-label="'+(isOff?"启用 ":"停用 ")+esc(dn)+'">'+(isOff?"启用":"停用")+'</button>'+
        '<button class="btn op" data-act="memdet" data-group="'+esc(g)+'" data-member="'+esc(m)+'" title="这一格单独定超时 / 冷却 / 原地重试，空着跟全局走">'+(S.memdet[g+"|"+m]?"收起这格设置":"这格设置")+'</button>'+
        '<button class="btn op danger-gap" title="从这个组里删除 '+esc(dn)+'（不会动供应商本身，别的组还在用它就没影响）" data-act="del-member" data-group="'+esc(g)+'" data-i="'+i+'" aria-label="从组里删除 '+esc(dn)+'">删除</button>'+
      '</span>'+
      memdetHtml(g, m)+
    '</div>';
  }).join("");
  return rows||'<div class="empty">空的，往下面加一个模型</div>';
}
function chainHmap(){
  var hmap={};
  if(S.state) S.state.groups.forEach(function(g){
    g.members.forEach(function(mm){ hmap[mm.id]=mm; });
  });
  return hmap;
}
function viewChains(){
  var c=S.cfg, names=Object.keys(c.chains);
  /* 顶部：全局健康摘要（统计卡），数字是运行态，一直显示 */
  var h='<div data-zone="stats">'+statsHtml()+'</div>';
  // 临时置顶提醒条，放在各组卡片之前，显眼
  h+='<div data-zone="pins">'+pinsHtml()+'</div>';
  // 操作说明条：写清楚怎么拖、停用/置顶是什么意思
  h+='<div class="note" style="margin-bottom:14px">'+
    '<span style="display:block">按顺序从上往下试：第一个能用就直接返回，坏了才看下一个，所以把最稳的放最上面。<br>'+
    '调顺序就按住每行最左边的 <b>⋮⋮</b> 上下拖——被拖的行跟着手走，其他行自动让位，拖到屏幕边上页面还会自己滚（拖完要点保存才写进配置）。<br>'+
    '「<b>停用</b>」把成员摘出去但不删配置（点保存后生效）；「<b>置顶</b>」让接下来一段时间先试它（<b>点了就生效，不用保存</b>，到期自动恢复）。<br>'+
    '「<b>加入子组</b>」把另一个路由组收进本组（在「成员与优先级」段底下）：占一格，调用时展开成那个组当前的成员、按那个组的顺序试（子组本身照样能被直接调用；子组不测速）。<br>'+
    '两者都只影响<b>之后发起的请求</b>：正在出字的流不会被掐断，别的会话也不会被牵连。<br>'+
    '客户端里的模型名就填<b>组名本身</b>，不用加 <code>combo:</code> 前缀（老写法还认，只是页面上不再显示）。</span></div>';
  if(!names.length){
    h+=emptyGuideHtml();
  }
  var hm=chainHmap();   // 整页建一次，所有组共用
  names.forEach(function(g){
    var memb=c.chains[g];
    var lastP=S.lastProv[g]||"";
    var opts=Object.keys(c.providers).map(function(p){
      return '<option value="'+esc(p)+'"'+(p===lastP?" selected":"")+'>'+esc(p)+'</option>';
    }).join("");
    var seg=S.gseg[g]||"members";
    h+='<div class="card" data-grpcard="'+esc(g)+'" data-oc="'+esc(g)+'">'+
      '<div class="card-h"><b class="mid" title="'+esc(g)+'">'+esc(g)+'</b>'+
        groupConcurHtml(g)+
        groupHealthHtml(g)+
        '<span class="grow"></span>'+
        exposePillHtml(g)+
        '<button class="btn sm" data-act="test" data-group="'+esc(g)+'" title="按组里的顺序，把每个启用的成员都发一个最小请求，逐个给结果。冷却中的成员也会测，测通了冷却直接解除">测一下</button>'+
        '<button class="btn ghost sm" data-act="speed-group" data-group="'+esc(g)+'" title="给这个组里每个启用的成员发一个极小的请求，各量一次 tok/s（只花一点点额度）">测速度</button>'+
        '<div class="more" data-more="'+esc(g)+'">'+
          '<button class="btn ghost sm icon" data-act="moretoggle" data-group="'+esc(g)+'" title="更多操作：复制模型名 / 按速度排 / 改名 / 删除">⋯</button>'+
          '<div class="menu">'+
            '<button data-act="copy" data-text="'+esc(g)+'">复制模型名</button>'+
            '<button data-act="sort-speed" data-group="'+esc(g)+'" title="按已测出来的速度从快到慢重排（没测过的排最后；只改本组顺序，点保存才生效）">按速度排</button>'+
            '<button data-act="rename-chain" data-group="'+esc(g)+'">改名</button>'+
            '<hr>'+
            '<button class="danger" data-act="del-chain" data-group="'+esc(g)+'">删除组…</button>'+
          '</div>'+
        '</div>'+
      '</div>'+
      '<div class="segbar">'+
        '<div class="seg">'+
          '<button class="'+(seg==="basic"?"on":"")+'" data-act="gseg" data-group="'+esc(g)+'" data-seg="basic">基本</button>'+
          '<button class="'+(seg==="basic"?"":"on")+'" data-act="gseg" data-group="'+esc(g)+'" data-seg="members">成员与优先级 <span class="cnt">'+memb.length+'</span></button>'+
        '</div>'+
        '<span class="seg-hint">'+(seg==="basic"?"暴露给下游、只给这一组的嘱咐，都在这改":"行尾「这格设置」直接改超时 / 冷却 / 重试，改完点顶栏保存")+'</span>'+
      '</div>'+
      '<div class="segpane'+(seg==="basic"?" on":"")+'" data-pane="basic"><div class="pad">'+
        (exposeOf(g)?'':'<div class="note warn" data-expwarn style="margin-bottom:12px"><span><b>下游现在看不见这一组</b>：/v1/models 里不列它，但客户端按正确模型名照样能调。子组引用不受这个开关影响。</span></div>')+
        '<div class="swrow"><div class="txt"><b>组嘱咐启用</b><span>关掉后这一组的嘱咐一个字不发（全局预设不受影响）。没写文案时这个开关不起作用</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("system_inject_by_chain",g,"on")+' '+((((c.system_inject_by_chain||{})[g]||{}).on)?"checked":"")+'><i></i></label></div>'+
        '<div class="swrow" data-expswrow>'+
          '<div class="txt"><b>暴露给下游</b><span>决定下游拉模型列表时看不看得见这一组。关掉后按正确模型名照样能调；子组引用不受这个开关影响。</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("system_inject_by_chain",g,"expose")+' '+(exposeOf(g)?"checked":"")+'><i></i></label>'+
        '</div>'+
        '<div class="swrow" data-balswrow>'+
          '<div class="txt"><b>均衡负载</b><span>打开后这一组不再优先压排最前、没满的成员能接活的成员，而是挑当下最闲的那个；会话亲和、置顶、降权照旧。关掉保持原来的优先顺序。</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("system_inject_by_chain",g,"balance")+' '+(balanceOf(g)?"checked":"")+'><i></i></label>'+
        '</div>'+
        '<div class="field" style="margin-top:14px"><label>只给这一组的嘱咐</label>'+
          '<textarea class="inp ta sm" '+P("system_inject_by_chain",g,"text")+' maxlength="2000" placeholder="留空则回落全局预设">'+esc(((c.system_inject_by_chain||{})[g]||{}).text||"")+'</textarea>'+
          '<div class="hint" style="margin-top:3px">拼进上游请求的 system 末尾，客户端看不到、不写历史。写了就完全顶替全局预设，留空则回落。'+
          '<button class="btn sm" style="margin-left:6px" data-act="clear-sys-inject" data-group="'+esc(g)+'">清空</button></div></div>'+
        groupSummaryHtml(g)+
      '</div></div>'+
      '<div class="segpane'+(seg==="basic"?"":" on")+'" data-pane="members"><div class="card-b tight" data-memlist="'+esc(g)+'">'+chainRowsHtml(g, hm)+'</div>'+
        (Object.keys(c.providers).length?'':'<div class="note warn" style="margin:12px 18px 0"><span>还没添加供应商，没地方拿模型。<button class="btn sm" style="margin-left:8px" data-act="tab" data-tab="providers">去添加供应商</button></span></div>')+
        '<div class="addzone">'+
          '<div class="addblock"><div class="addtitle">加入模型 <span class="sub">选供应商，输入即过滤</span></div>'+
            '<div class="flexrow" style="flex-wrap:wrap" data-addrow="'+esc(g)+'">'+
              '<select class="inp" style="width:130px;flex:none">'+opts+'</select>'+
              '<div class="mwrap" style="flex:none;width:240px;min-width:240px">'+
                '<input class="inp mono" data-minput="'+esc(g)+'" autocomplete="off" placeholder="点一下列出模型，或直接打字过滤">'+
                '<div class="mdrop" data-mdrop="'+esc(g)+'" hidden></div>'+
              '</div>'+
              '<button class="btn" data-act="pull-for" data-group="'+esc(g)+'">拉模型列表</button>'+
              '<button class="btn primary" data-act="add-member" data-group="'+esc(g)+'">加入</button>'+
            '</div></div>'+
          '<div class="addblock"><div class="addtitle">加入子组 <span class="sub">候选常驻，点一下直接挑</span></div>'+
            '<div class="flexrow" style="flex-wrap:wrap" data-subpick="'+esc(g)+'">'+
              '<div class="mwrap" style="flex:none;width:160px;min-width:160px">'+
                '<input class="inp" data-sudin autocomplete="off" placeholder="搜索组名，点一下直接挑">'+
                '<div class="mdrop" data-suddrop hidden></div>'+
              '</div>'+
              '<button class="btn primary" data-act="addsub" data-group="'+esc(g)+'">加入子组</button>'+
            '</div>'+
            '<div class="hint" style="font-size:11.5px;color:var(--dim2);margin-top:7px">子组得先是一个独立的路由组；本组自己、已经引用过的、加上会成环的会在候选里置灰并写明原因。加入后拖一下就能调位置。</div>'+
          '</div>'+
        '</div>'+
      '</div>'+
      '<div class="tres" data-tres="'+esc(g)+'" style="padding:0 18px">'+testBox(g)+'</div>'+
    '</div>';
  });
  // 空态那张引导卡里已经有「直接建路由组」，这里再放一个就重复了
  if(names.length) h+='<button class="btn" data-act="add-chain">＋ 新建路由组</button>';
  // 查账和接客户端的说明都收在页面末尾：最近调用默认折叠，展开才占地方
  if(names.length) h+='<div data-zone="logcard">'+logCardHtml()+'</div>';
  h+=connectHtml();
  return h;
}

/* ---------------- 供应商 ---------------- */
/* 页面显示顺序：浏览器本地存的展示顺序优先，没排过的新供应商按配置顺序跟在后面。
   纯粹为了"看着顺眼"，不影响路由；存在 localStorage，每个浏览器各排各的。 */
function provOrder(){
  var saved;
  try{ saved=JSON.parse(localStorage.getItem("prov_order")||"[]"); }catch(e){ saved=[]; }
  var names=Object.keys(S.cfg.providers);
  return saved.filter(function(n){ return names.indexOf(n)>=0; })
    .concat(names.filter(function(n){ return saved.indexOf(n)<0; }));
}
function saveProvOrder(names){
  try{ localStorage.setItem("prov_order", JSON.stringify(names)); }catch(e){}
}
function viewProviders(){
  var c=S.cfg, names=provOrder();
  var h='<div class="note" style="margin-bottom:14px"><span>'+
    '密钥存在本机 config.json 里，页面只显示「已设置」，不会回显明文，截图发出去也不会漏。'+
    '右边目录里按住 <b>⋮⋮</b> 可以拖动供应商换显示位置（只影响这里的排列，不影响路由）。模型清单不在这里列：点路由组卡片里的「加入模型」或「拉模型列表」，当场拉这一家的模型。</span></div>';
  h+='<div class="searchbar"><div class="mwrap" style="flex:1;max-width:320px">'+
     '<input class="inp" data-provq value="'+esc(S.provQ||'')+'" placeholder="按供应商名过滤"></div></div>';
  if(!names.length) h+='<div class="card"><div class="empty">还没有供应商<br><br><button class="btn primary" data-act="add-provider">添加一个</button></div></div>';
  names.forEach(function(n){
    var p=c.providers[n];
    var pid=p&&p.pid;
    var refs=Object.keys(c.chains).filter(function(g){
      return c.chains[g].some(function(m){ var x=m.indexOf("/")>=0?m.slice(0,m.indexOf("/")):m; return x===n || (pid&&x===pid); });
    });
    h+='<div class="card" data-pvcard="'+esc(n)+'" data-oc="'+esc(n)+'">'+
      '<div class="card-h"><b data-pvhead="'+esc(n)+'" title="'+esc(n)+'">'+esc(n)+'</b>'+
        (p.key_set?'<span class="tag ok">密钥已设置</span>':'<span class="tag warn">还没有密钥</span>')+
        '<span class="grow"></span>'+
        '<button class="btn ghost sm" data-act="pull-models" data-name="'+esc(n)+'">拉模型列表</button>'+
        '<button class="btn ghost sm" data-act="del-provider" data-name="'+esc(n)+'">删除</button>'+
      '</div>'+
      '<div class="card-b">'+
        '<div class="grid2">'+
          '<div class="field"><label>供应商名</label>'+
            '<input class="inp" data-provname="'+esc(n)+'" value="'+esc(n)+'" title="名字直接在这里改。改完保存，所有路由组里这个供应商的成员会一起换成新名字">'+
            '<div class="hint">也是组里成员的前缀（比如 <code>'+esc(n)+'/模型名</code>）</div></div>'+
          '<div class="field"><label>接口地址</label>'+
            '<input class="inp mono" '+P("providers",n,"base")+'" value="'+esc(p.base||"")+'" placeholder="https://api.example.com/v1">'+
            '<div class="hint">带不带 <code>/v1</code> 都行，程序会自己补。<br>选 Anthropic 协议时<strong>不要</strong>写 <code>/v1/messages</code>——客户端会自己补，写了会变双拼 <code>/v1/messages/v1/messages</code> 导致 404。</div></div>'+
        '</div>'+
        '<div class="field" style="max-width:420px"><label>协议</label>'+
          '<select class="inp" '+P("providers",n,"protocol")+'>'+
            '<option value=""'+((p.protocol||"")!=="anthropic"?" selected":"")+'>OpenAI 兼容（大多数供应商）</option>'+
            '<option value="anthropic"'+(p.protocol==="anthropic"?" selected":"")+'>Anthropic 原生（/v1/messages）</option>'+
          '</select>'+
          '<div class="hint">这家上游说的是哪种话。选 Anthropic 后请求按 <code>/v1/messages</code> 发，密钥填官方那个 <code>x-api-key</code>。</div></div>'+
        '<div class="field"><label>密钥</label>'+
          '<div class="flexrow">'+
            '<input class="inp mono'+(p.key?" dirty-key":"")+'" '+P("providers",n,"key")+' '+
              (p.key_clear?'type="password" value=""'
              :(p.key_set?'type="text" readonly value="'+esc(p.key_mask||"")+'" data-mask="1" data-maskv="'+esc(p.key_mask||"")+'" data-unlock="1" title="框里是掩码，不是完整密钥：点「显示」看完整密钥；点一下框可以输入新密钥"'
              :'type="password" value="'+esc(p.key||"")+'"'))+
              ' placeholder="'+esc(p.key_clear?"将清除已保存的密钥":"粘贴新密钥，留空保持不变")+'">'+
            '<button class="btn" data-act="eye" data-name="'+esc(n)+'" title="看完整密钥：点一下取出明文，再点藏回掩码。输入新密钥时点它只是切换明文/隐藏">显示</button>'+
            (p.key_set?'<button class="btn danger" data-act="clear-key" data-name="'+esc(n)+'">清除</button>':'')+
          '</div>'+
          '<div class="hint">'+(p.key?'<b style="color:#b45309">新密钥已填，但还没保存</b>，点下面的「保存并生效」才会写进文件。'
            :(p.key_clear?'保存后这个供应商就没有密钥了。重新输入可取消。'
            :'本机很多供应商不需要密钥，留空也能用。'))+'</div>'+
        '</div>'+
        (refs.length?'<div class="hint" style="margin-top:-4px">被这些组使用：'+esc(refs.join("、"))+
          '（删除这个供应商时可以连组里的成员一起删）</div>':'')+
      '</div>'+
      '<div class="pm" data-pm="'+esc(n)+'" style="padding:0 18px 12px"></div>'+
    '</div>';
  });
  h+='<button class="btn" data-act="add-provider">＋ 添加供应商</button>';
  return h;
}

/* ---------------- 别名 ---------------- */
/* 过滤条只是把行藏起来，不改配置（列表整页重绘后由 render() 调一次还原） */
function applyAliasFilter(){
  if(S.tab!=="aliases") return;
  var q=(S.aliasQ||"").trim().toLowerCase();
  [].forEach.call(document.querySelectorAll("#view [data-aliasrow]"), function(row){
    var k=(row.getAttribute("data-aliasrow")||"").toLowerCase();
    row.style.display=(!q||k.indexOf(q)>=0)?"":"none";
  });
}
function applyProvFilter(){
  if(S.tab!=="providers") return;
  var q=(S.provQ||"").trim().toLowerCase();
  [].forEach.call(document.querySelectorAll('#view .card[data-oc]'), function(cd){
    var nm=(cd.getAttribute("data-oc")||"").toLowerCase();
    cd.style.display=(!q||nm.indexOf(q)>=0)?"":"none";
  });
}
function viewAliases(){
  var c=S.cfg, groups=Object.keys(c.chains), keys=Object.keys(c.aliases);
  var h='<div class="card" data-oc="默认组"><div class="card-h"><b>默认组</b>'+
      '<span class="grow"></span><span class="dim2" style="font-size:11.5px">客户端不填 model 时走这个组</span></div>'+
    '<div class="card-b"><div class="radios">'+
      '<label class="rrow'+(c.default_chain?"":" on")+'"><input type="radio" name="defchain" value="" '+P("default_chain")+' '+(c.default_chain?"":"checked")+'>'+
        '<span><b>不指定</b><span class="dim2">模型名对不上就直接报错，不偷偷换人</span></span></label>'+
      groups.map(function(g){
        return '<label class="rrow'+(c.default_chain===g?" on":"")+'"><input type="radio" name="defchain" value="'+esc(g)+'" '+P("default_chain")+' '+(c.default_chain===g?"checked":"")+'>'+
          '<span><b class="mono">'+esc(g)+'</b><span class="dim2">没写 model 的请求都走它</span></span></label>';
      }).join("")+
    '</div>'+
    (groups.length?'':'<div class="hint" style="margin-top:8px">还没有路由组，先去「路由组」建一个。</div>')+
    '</div></div>';

  h+='<div class="card" data-oc="别名"><div class="card-h"><b>别名</b><span class="grow"></span>'+
     '<span class="dim2" style="font-size:11.5px">客户端写左边的名字，实际走右边这个组</span></div>'+
     '<div class="card-b" style="padding-bottom:12px"><div class="searchbar">'+
       '<input class="inp" data-aliasq value="'+esc(S.aliasQ||'')+'" placeholder="按别名过滤（只滤显示，不删东西）">'+
     '</div></div>';
  if(!keys.length) h+='<div class="empty">还没有别名。比如把 <code>gpt-4o</code> 指到你自己的组。</div>';
  else{
    h+='<div class="card-b tight">';
    keys.forEach(function(a){
      h+='<div class="aliasrow" data-aliasrow="'+esc(a)+'">'+
        '<input class="inp mono ln" data-alias="'+esc(a)+'" value="'+esc(a)+'" title="客户端写这个名字">'+
        '<select class="inp gn" '+P("aliases",a)+'>'+
          groups.map(function(g){ return '<option value="'+esc(g)+'"'+(c.aliases[a]===g?" selected":"")+'>'+esc(g)+'</option>'; }).join("")+
        '</select>'+
        '<div class="ops"><button class="btn sm" data-act="del-alias" data-name="'+esc(a)+'" title="删掉这个别名，客户端里这个别名从此不再可用">删除</button></div>'+
      '</div>';
    });
    h+='</div>';
  }
  h+='<div class="card-b"><button class="btn" data-act="add-alias">＋ 添加别名</button></div></div>';
  return h;
}

/* ---------------- 参数 ---------------- */
/* 「高级」面板展开着没有：只有用户点标题才会变。
   放内存（和翻页、展开行同一套口径），刷新页面回到默认收起；
   存 localStorage 的话，以后想回到"默认收起"得去清缓存，不值当。 */
function advOpenAttr(){ return S.advOpen?" open":""; }
function injOpenAttr(){ return S.injOpen?" open":""; }
function cdOpenAttr(){ return S.cdOpen?" open":""; }
function cd2OpenAttr(){ return S.cd2Open?" open":""; }
function logOpenAttr(){ return S.logOpenCard?" open":""; }
/* 并发上限卡里「路由自己学到的」那一块：随运行态变，单独成 zone */
function ccAutoHtml(){
  var sc=(S.state&&S.state.concur)||{};
  var has=false;
  Object.keys(sc).forEach(function(m){ if((sc[m]||{}).src==="auto") has=true; });
  if(!has) return "";
  return '<div style="margin-top:12px;padding-top:10px;border-top:1px dashed var(--line2)">'+
    '<div class="hint" style="margin-bottom:6px">路由自己学到的（观察撞车得来，不进配置文件）：</div>'+
    Object.keys(sc).map(function(m){
      var v=sc[m];
      if(v.src!=="auto") return "";
      return '<span class="chip" style="cursor:default" title="'+esc(v.why||"")+'">'+esc(m)+' → '+v.cap+'（自动）'+
        ' <button class="btn sm" style="height:20px;padding:0 6px;margin-left:2px" data-act="forget-cc" data-member="'+esc(m)+'" title="忘掉这个自学值，让它重新观察">忘掉</button></span>';
    }).join("")+
    ' <button class="btn sm" data-act="forget-cc" data-member="" title="把所有自学值清掉，从零开始学">全部忘掉</button>'+
    '</div>';
}
/* 端口那行的说明：随实际监听端口变，单独成 zone */
function portHintHtml(){
  var c=S.cfg;
  return '现在实际在 <code>127.0.0.1:'+esc((S.state&&S.state.port)||c.listen_port)+'</code> 上跑。'+
    (S.state&&String(S.state.port)!==String(c.listen_port)
      ?'改成 '+esc(c.listen_port)+' 之后，<b>要重启才生效</b>。'
      :'改完要重启程序才生效。');
}
function viewSettings(){
  var c=S.cfg;
  var dflt=(S.meta&&S.meta.defaults)||{};
  // 只看 cfg 里真有这份键的：缺键 == 在用出厂值，不该标成「被改过」
  var diffs=Object.keys(dflt).filter(function(k){ return k in c && JSON.stringify(dflt[k])!==JSON.stringify(c[k]); });
  var nCc=Object.keys(c.concurrency_by_member||{}).length;
  var nTm=Object.keys(c.timeout_by_member||{}).length;
  var nCd=Object.keys(c.cooldown_by_member||{}).length;
  function row(title, hint, key, unit){
    return '<div class="prow"><div class="t"><b>'+title+'</b><span>'+hint+'</span></div>'+
      '<div class="flexrow">'+
        '<div class="numwrap"><input class="inp" type="number" '+P(key)+' data-type="num" value="'+esc(c[key])+'">'+
          '<span class="unit">'+unit+'</span></div>'+
        '<button class="btn op" data-act="reset" data-key="'+key+'" title="恢复推荐值 '+S.meta.defaults[key]+'">恢复默认</button>'+
      '</div></div>';
  }
  // 统计卡：一眼看清全局默认值现在是什么、改过几项、按模型单独设了几条
  var h='<div class="sumstrip" data-oc="设置概览">'+
    '<div class="cell"><b>'+esc(c.silent_timeout)+' 秒</b><span>流式首字超时</span></div>'+
    '<div class="cell"><b>'+esc(c.fail_threshold)+' 次</b><span>连续失败才冷却</span></div>'+
    '<div class="cell"><b>'+diffs.length+' 项</b><span>和出厂值不同</span></div>'+
    '<div class="cell"><b>'+(nCc+nTm+nCd)+' 条</b><span>按模型单独设的</span></div>'+
    '</div>'+
    // 说明条：讲清楚这页只管全局、能跟着单个模型走的都去哪了
    '<div class="note" style="margin:14px 0"><span>这页只管<b>全局默认值</b>。能跟着单个模型走的设置（单格超时 / 冷却 / 重试）'+
    '已经挪到「<b>路由组</b>」页每一行的「这格设置」里，在那里能一个一个精确改。'+
    '本页下面「按模型单独调（批量）」只做<b>批量添删</b>；要精确改某一条，去路由组页那一行。</span></div>'+
    '<div class="card" data-oc="超时与并发"><div class="card-h"><b>超时与并发</b><span class="grow"></span>'+
    '<span class="dim2" style="font-size:11.5px">平时不用动</span></div><div class="card-b">'+
    row("同时进行的请求数","超过这个数的请求会排队，不会当场拒绝","max_concurrency","个")+
    row("排队最多等","排太久还没轮到就返回 503，避免客户端一直卡着","queue_timeout","秒")+
    row("流式首字超时","流式回答多久没吐出第一个字，就判定这个模型没响应、换下一个","silent_timeout","秒")+
  '</div></div>';

  h+='<div class="card" data-oc="服务"><div class="card-h"><b>服务</b></div><div class="card-b">'+
    '<div class="grid2">'+
      '<div class="field"><label>监听端口</label>'+
        '<input class="inp" type="number" '+P("listen_port")+' data-type="num" value="'+esc(c.listen_port)+'">'+
        '<div class="hint" data-zone="porthint">'+portHintHtml()+'</div></div>'+
      '<div class="field"><label>接口口令（可留空）</label>'+
        '<div class="flexrow">'+
          '<input class="inp mono" '+P("listen_key")+' '+
            (c.listen_key_clear?'type="password" value=""'
            :(c.listen_key_set?'type="text" readonly value="'+esc(c.listen_key_mask||"")+'" data-mask="1" data-maskv="'+esc(c.listen_key_mask||"")+'" data-unlock="1" title="框里是掩码：点「显示」看完整口令；点一下框可以输入新口令"'
            :'type="password" value=""'))+
            ' placeholder="'+esc(c.listen_key_clear?"将清除口令":"粘贴新口令，留空保持不变")+'">'+
          (c.listen_key_set?'<button class="btn" data-act="eye" data-name="_listen" title="看完整口令：点一下取出明文，再点藏回掩码。输入新口令时点它只是切换明文/隐藏">显示</button>':'')+
          (c.listen_key_set?'<button class="btn danger" data-act="clear-key2">清除</button>':'')+
        '</div>'+
        '<div class="hint">这是给<b>客户端调用 /v1</b> 用的口令，跟打开这个页面无关，页面永远不问密码。自己用就留空。'+
          (c.listen_key_auto?'<br><b style="color:#b45309">现在这串是程序首次启动时自动生成的</b>，不是你设的；自己改过口令后这句会消失。':'')+'</div></div>'+
    '</div>'+
    '<div class="swrow"><div class="txt"><b>启动时自动打开这个页面</b><span>改了要重启才生效</span></div>'+
      '<label class="sw"><input type="checkbox" '+P("open_browser")+'" '+(c.open_browser?"checked":"")+'><i></i></label></div>'+
    '<div class="field"><label>思考处理</label><div class="seg">'+
      '<button data-act="seg" '+P("thinking_mode")+' data-val="standard" class="'+(c.thinking_mode!=="pure"&&c.thinking_mode!=="compat"?"on":"")+'">标准（推荐）</button>'+
      '<button data-act="seg" '+P("thinking_mode")+' data-val="pure" class="'+(c.thinking_mode==="pure"?"on":"")+'">纯净</button>'+
      '<button data-act="seg" '+P("thinking_mode")+' data-val="compat" class="'+(c.thinking_mode==="compat"?"on":"")+'">兼容</button>'+
    '</div><div class="hint"><b>标准</b>：思考按独立字段下发，客户端折叠收纳，正文干净。'+
      '<b>纯净</b>：思考只在本机消化、一个字都不发给客户端——接会外显思考或把思考写回历史的客户端（自研 App、Open WebUI 旧版）就用它，Claud APP 实测根治「思考铺满正文、旧会话挂」。'+
      '<b>兼容</b>：思考包成 &lt;think&gt;…&lt;/think&gt; 混进正文——给只认正文的客户端。'+
      '带工具的请求（agent 类）始终会回传历史思考，工具循环不受影响。'+
      '高级项（思考字段名 / 历史思考回传）改 config.json 可调，平时不用动。</div></div>'+
    '<div class="swrow"><div class="txt"><b>思考打转防范</b><span>思考陷入死循环时自动切断，同成员重试一次；也能在「进行中的调用」手动切断</span></div>'+
      '<label class="sw"><input type="checkbox" '+P("loop_guard")+' '+(c.loop_guard?"checked":"")+'><i></i></label></div>'+
    row("重复阈值","同一段思考原样/近原样连续重复到这个次数才判打转（默认 3，范围 2~12）；正常长思考不会被碰","loop_repeat_threshold","次")+
  '</div></div>';

  var cd=c.cooldown||{};
  function cdCell(k, f, unit, step){
    return '<label class="cdcell">'+unit[0]+
      '<div class="numwrap"><input class="inp" type="number"'+(step?' step="'+step+'"':'')+' '+
        P("cooldown", k, f)+' data-type="num" value="'+esc((cd[k]||{})[f])+'">'+
        '<span class="unit">'+unit[1]+'</span></div></label>';
  }
  function cdRow(k, label, hint){
    return '<div class="cdrow"><div class="cdname">'+label+'<span>'+hint+'</span></div>'+
      cdCell(k,"base",["起始","秒"])+cdCell(k,"max",["封顶","秒"])+cdCell(k,"mult",["倍数","倍"],"0.5")+
    '</div>';
  }
  var ovs=c.cooldown_by_member||{};
  var allm=[];
  // chains 里是 pid 串；下拉给人挑的是显示名，写进配置前再翻回去
  Object.keys(c.chains).forEach(function(g){ c.chains[g].forEach(function(m){ var dn=dispName(m); if(allm.indexOf(dn)<0) allm.push(dn); }); });
  h+='<div class="card" data-oc="失败了怎么办"><div class="card-h"><b>失败了怎么办</b>'+
      '<span class="grow"></span><span class="dim2" style="font-size:11.5px">模型失败后先歇一会儿再试它</span></div>'+
    '<div class="card-b">'+
      row("连续失败几次才冷却","2 = 连着挂两次才歇（默认，抖一下不至于少一个能用的人）；1 = 挂一次就歇","fail_threshold","次")+
      row("连续软失败几次升级","反复 5xx/断流不再无限当「抖一下」：连着抖这么多次就照真失败记账冷却；1~10，默认 3。0 = 关掉升级（回到「抖动一律只降权」）","soft_fail_streak","次")+
      row("软失败连续窗口","超过这个秒数没再失败，连续计数归零（别把几天前的失败连到一起）。默认 600 秒","soft_streak_window","秒")+
      '<div class="field"><label>成功一次之后</label><div class="seg">'+
        '<button data-act="seg" '+P("heal_on_success")+' data-val="reset" class="'+(c.heal_on_success!=="step"?"on":"")+'">直接恢复（推荐）</button>'+
        '<button data-act="seg" '+P("heal_on_success")+' data-val="step" class="'+(c.heal_on_success==="step"?"on":"")+'">一级一级恢复</button>'+
      '</div><div class="hint">直接恢复：成功一次就清零，从头算。'+
        '一级一级恢复：失败两次的模型成功一次只是变成“失败一次”，再成功一次才算好。'+
        '时好时坏的线路用这个，省得它在「刚解冻 ↔ 又冻上」之间来回抖。</div></div>'+
      '<div class="hint" style="margin-top:12px">各种失败<b>按类型</b>分别歇多久在「高级」里；要<b>单独给某个模型</b>定冷却，用下面「按模型单独调（批量）」的「冷却时长」段，或去路由组页那一行的「这格设置」。默认值够用。</div>'+
    '</div></div>';

  var ccs=c.concurrency_by_member||{};

  h+='<div class="card" data-oc="测速"><div class="card-h"><b>测速</b><span class="grow"></span>'+
      '<span class="dim2" style="font-size:11.5px">按输出 200 token 折算平均速度</span></div>'+
    '<div class="card-b">'+
      row("测速请求最多输出","测速就是发一个极小的请求让它数 20 个数。越小越省额度；"+
          "太小样本少、抖动大，量出来不准，所以最少给 64", "speed_max_tokens","token")+
      '<div class="swrow"><div class="txt"><b>给思考模型留余量</b>'+
        '<span>o1 / R1 这类模型会先思考再出正文。注意：思考 token 不受 max_tokens 约束，'+
        '模型想多久就想多久，提示词也拦不住——所以测速成本对思考型模型封不住顶，'+
        '只有时间封顶（单次最多 90 秒，也不超过你设的单次读取超时，到点掐断）。这个开关只是把测速请求抬高到至少 '+
        '128 token，给正文留点空间</span></div>'+
        '<label class="sw"><input type="checkbox" '+P("speed_think_headroom")+'" '+
          (c.speed_think_headroom?"checked":"")+'><i></i></label></div>'+
      '<div class="hint" style="margin-top:10px">提示词固定是一句英文短句，不会用你的对话内容，'+
        '测速不该比正经请求还费额度。读数按一轮输出 200 token 折算：首字等多久 + 之后按实测出字速度'+
        '吐 200 字要多久，加起来除 200；首字等待算在里面、不扣掉——响应卡的那种模型，折算出来自然就慢。'+
        '结果存在 speed.json，重启后还在；到「路由组」页，在成员那一行点「测速」就行。</div>'+
    '</div></div>';

  // ---- 慢模型的耐心值 ----
  // 有的模型能用但慢（有的免费渠道开口要 60 秒）。全局首字超时是 45 秒（流式），
  // 它必然被掐死；而「测试」按钮走非流式、等得更久——于是"测试能通、真用就挂"。
  var tbm=c.timeout_by_member||{};

  // ---- 按模型单独调（批量） ----
  // 能跟着单个模型走的设置都收进这一张卡，用分段条切换；逐格精确改仍在路由组页那一行
  var segx=S.setseg||"cc";
  var ccPane='<div class="hint" style="margin-bottom:10px">有些模型（尤其免费额度那几家）不支持同时跑两个请求，'+
    '两个一起打就报限流或超时——但模型本身其实是好的。这里填了上限，路由就会<b>排队换人</b>，'+
    '而不是把撞车当故障把它冻起来。<b>空着＝不限</b>，路由也会自己观察：'+
    '撞过一次就自动学一个上限，之后连续跑通几次再慢慢放宽。要精确到「这一组里的这一格」，去路由组页那一行的「这格设置」。</div>'+
    '<div class="flexrow" style="flex-wrap:wrap">'+
      '<select class="inp cdsel" id="ccsel">'+
        allm.map(function(m){ return '<option value="'+esc(m)+'">'+esc(m)+'</option>'; }).join("")+
      '</select>'+
      '<div class="numwrap"><input class="inp" id="ccnum" type="number" min="1" max="64" placeholder="例如 1">'+
        '<span class="unit">个</span></div>'+
      '<button class="btn" data-act="add-cc">添加</button>'+
    '</div>'+
    (Object.keys(ccs).length?'<div style="margin-top:10px">'+Object.keys(ccs).map(function(m){
      return '<span class="chip" style="cursor:default">'+esc(dispName(m))+' → 同时最多 '+esc(ccs[m])+' 个'+
        '<button class="btn sm" style="height:20px;padding:0 6px;margin-left:6px" data-act="del-cc" data-member="'+esc(m)+'" title="删掉这条手填上限，改回不限（自己学到的值不受影响）">删除</button></span>';
    }).join("")+'</div>':'')+
    '<div data-zone="ccauto">'+ccAutoHtml()+'</div>';
  var tmPane='<div class="hint" style="margin-bottom:10px">全局首字超时是 <b>'+esc(c.silent_timeout)+' 秒</b>（流式）/<b>'+
    esc(c.plain_first_timeout)+' 秒</b>（非流式）。慢模型在这段时间里还没开口，就会被判死、换人、记一笔——'+
    '而它其实只是慢。这里给它单独一个更大的耐心值，别的成员不受影响。要精确到「这一组里的这一格」，去路由组页那一行的「这格设置」。<br>'+
    '「按历史推荐」会翻调用记录里这个成员真实跑通的耗时，给一个够用的值（拿不到样本就不会乱填）。</div>'+
    (allm.length?
    '<div class="flexrow" style="flex-wrap:wrap">'+
      '<select class="inp cdsel" id="tmsel">'+
        allm.map(function(m){ return '<option value="'+esc(m)+'">'+esc(m)+'</option>'; }).join("")+
      '</select>'+
      '<div class="numwrap"><input class="inp" id="tmnum" type="number" min="1" max="900" placeholder="例如 90">'+
        '<span class="unit">秒</span></div>'+
      '<button class="btn" data-act="add-tm">添加</button>'+
      '<button class="btn op" data-act="suggest-tm" title="按调用记录里真实跑通的耗时算建议值，填进下面这几条">按历史推荐</button>'+
    '</div>':'<div class="hint">还没有可选的模型（先建路由组并加成员）。')+
    (Object.keys(tbm).length?'<div style="margin-top:10px">'+Object.keys(tbm).map(function(m){
      var v=tbm[m]||{};
      var txt="首字 "+esc(v.silent||v.plain_first||"?")+" 秒";
      if(v.request) txt+=" / 整轮最多 "+esc(v.request)+" 秒";
      return '<span class="chip" style="cursor:default" title="只影响这个成员，不影响全局超时">'+esc(dispName(m))+' → '+txt+
        '<button class="btn sm" style="height:20px;padding:0 6px;margin-left:6px" data-act="del-tm" data-member="'+esc(m)+'" title="删掉这条，改回跟随全局超时">删除</button></span>';
    }).join("")+'</div>':'')+'<div class="note" style="margin-top:12px"><span>单格重试（原地重试次数 / 间隔）已经挪到路由组页每行的「这格设置」，这里不再重复一套。</span></div>';
  var cdPane='<div class="hint" style="margin:0 0 8px">想给某个模型单独定冷却就加一条，可以比通用设置<b>长</b>（贵的那家挂一次就停半小时），'+
    '也可以比它<b>短</b>（便宜又稳的那家，挂完 10 秒就让它再试）。填秒数是固定值，不再按失败次数往上翻；这一条会盖掉「高级」里的类型设置。</div>'+
    (allm.length?
    '<div class="flexrow" style="flex-wrap:wrap">'+
      '<select class="inp cdsel" id="cdsel">'+
        allm.map(function(m){ return '<option value="'+esc(m)+'">'+esc(m)+'</option>'; }).join("")+
      '</select>'+
      '<div class="numwrap cdsecwrap"><input class="inp" id="cdsec" type="number" min="1" placeholder="例如 10 或 600">'+
        '<span class="unit">秒</span></div>'+
      '<button class="btn" data-act="add-cd">添加</button>'+
    '</div>':'<div class="hint">还没有可选的模型（先建路由组并加成员）。')+
    (Object.keys(ovs).length?'<div style="margin-top:10px">'+Object.keys(ovs).map(function(m){
      var v=ovs[m];
      // 标清「固定」：这条不跟着失败次数翻倍，填多少就是多少（填 10 也不会涨）
      var txt = (typeof v==="object") ? ("起始 "+v.base+" 秒"+(v.max?" / 封顶 "+v.max+" 秒":"")+(v.mult?" / ×"+v.mult:""))
                                      : ("固定 "+v+" 秒");
      return '<span class="chip" style="cursor:default">'+esc(dispName(m))+' → '+txt+
        '<button class="btn sm" style="height:20px;padding:0 6px;margin-left:6px" data-act="del-cd" data-member="'+esc(m)+'" title="删掉这条单独设置，这个模型改回按错误类型的通用冷却">删除</button></span>';
    }).join("")+'</div>':'')+'<div class="note" style="margin-top:12px"><span>单格冷却（失败次数 / 起始秒数）已经挪到路由组页每行的「这格设置」，这里不再重复一套。</span></div>';
  h+='<div class="card" data-oc="按模型单独调"><div class="card-h"><b>按模型单独调</b>'+
      '<span class="grow"></span><span class="dim2" style="font-size:11.5px">批量添删；精确到某一格的改法在路由组页每行「这格设置」</span></div>'+
    '<div class="segbar">'+
      '<div class="seg">'+
        '<button class="'+(segx==="cc"?"on":"")+'" data-act="setseg" data-seg="cc">并发上限 <span class="cnt">'+nCc+'</span></button>'+
        '<button class="'+(segx==="tm"?"on":"")+'" data-act="setseg" data-seg="tm">超时耐心 <span class="cnt">'+nTm+'</span></button>'+
        '<button class="'+(segx==="cd"?"on":"")+'" data-act="setseg" data-seg="cd">冷却时长 <span class="cnt">'+nCd+'</span></button>'+
      '</div>'+
      '<span class="seg-hint">'+(segx==="cc"?"同时有几个请求能打同一个模型":segx==="tm"?"首字多久没吐字就算它没响应":"失败后固定歇多久（不随次数翻倍）")+'</span>'+
    '</div>'+
    '<div class="segpane'+(segx==="cc"?" on":"")+'"><div class="pad">'+ccPane+'</div></div>'+
    '<div class="segpane'+(segx==="tm"?" on":"")+'"><div class="pad">'+tmPane+'</div></div>'+
    '<div class="segpane'+(segx==="cd"?" on":"")+'"><div class="pad">'+cdPane+'</div></div>'+
  '</div>';

  // ---- 高级（低频、偏技术，折叠起来） ----
  // 展开状态由 S.advOpen 托管：轮询每 5 秒把 #view 整个重建一次，不托管的话
  // 用户刚展开、读着读着就自己收回去了（原生 details 的 open 只活在这一份 DOM 上）。
  h+='<div class="card" data-oc="高级"><div class="card-h"><b>高级</b><span class="grow"></span>'+
      '<span class="dim2" style="font-size:11.5px">低频、偏技术，不确定就别动</span></div>'+
    '<div class="card-b"><details id="advbox"'+advOpenAttr()+'><summary style="cursor:pointer;font-size:12.5px;font-weight:600;color:var(--ink)">展开看（10 项）</summary>'+
      '<div style="margin-top:14px">'+
        row("单次读取超时","一个成员整轮最多读多久。出字流畅（帧间隔没超静默限制、且不超过 10 秒）会自动续期，总时长最多 4 倍封顶；整组有时限时以组为先。慢模型排前面时可以给大点","request_timeout","秒")+
        row("整组总时限","一组试下来最多花多久，超了就不试了。填 0 = <b>不限</b>（慢模型排在后面时不会被前面的人吃光时间），兜底交给下面的「保险丝」","chain_timeout","秒")+
        row("非流式首字超时","一次性回答（stream=false）多久没回音就换人","plain_first_timeout","秒")+
        '<div class="swrow"><div class="txt"><b>分离内嵌思考标签</b><span>有的上游把思考直接混在正文里，打开后剥出来放进标准的思考字段，正文保持干净（改完要保存）</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("split_embedded_think")+'" '+((c.split_embedded_think!==false)?"checked":"")+'><i></i></label></div>'+
        '<div class="swrow"><div class="txt"><b>残片自动唤醒</b><span>模型想把一半的话说成内部指令、标记没发完就收场，导致整轮什么都没产出。打开后会自动再要一次「接着说」（改完要保存）</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("dsml_wakeup")+'" '+((c.dsml_wakeup!==false)?"checked":"")+'><i></i></label></div>'+
      '<div class="swrow"><div class="txt"><b>工具调用拼完整再发</b><span>上游是边算边把工具调用拆成碎片传下来的。打开后这些碎片先扣在网关里，等上游说完了再一次性交给客户端——放出去之前还会校验每个工具调用的参数是不是完整 JSON。上游半路断了或者参数是半截的，半成品一律丢掉、让同一个模型干净地重来一次（一次请求只重来一次），客户端拿不到半截 JSON。关掉＝边收边发，断了只能报错（改完要保存）</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("hold_tool_calls")+'" '+((c.hold_tool_calls!==false)?"checked":"")+'><i></i></label></div>'+
        '<div class="swrow"><div class="txt"><b>修复正文里的工具调用标记</b><span>有的上游把工具调用当正文吐出来（满屏 &lt;xxx_tool_call&gt; 标记），客户端既看不到工具调用也看不到回答，这一轮就白跑了。打开后网关把这些标记认出来、换成真正的工具调用；名字对不上请求里声明过的工具、或参数不是合法 JSON 的，只删标记不造调用。关掉＝原样透传（改完要保存）</span></div>'+
          '<label class="sw"><input type="checkbox" '+P("tool_markup_repair")+'" '+((c.tool_markup_repair!==false)?"checked":"")+'><i></i></label></div>'+
        row("抖动后排队尾多久","抖一下不算故障，只是这段时间它排在队尾、最后才轮到。0 = 关掉（抖一下就按失败记一笔）","demote_seconds","秒")+
        row("抖动时原地重试次数","抖一下（限流 / 超时 / 5xx / 连不上）时，同一个模型先原地重试几次再换下一个。0 = 关掉（一抖就换人）。适合「额度多但不稳」的上游模型，少浪费它的额度、也少把提示缓存炸掉","inline_retry","次")+
        row("原地重试间隔","每次原地重试前先歇几秒。0 = 不等待、立刻连打（上游可能更反感这个刚被限流的模型）","inline_retry_wait","秒")+
        row("保险丝","整组总时限填 0（不限）时才生效：组里还有成员在冷却/排队就一直等，到点才放弃（不记任何成员失败）。只为防一个卡死的连接永远占着并发槽","chain_fuse","秒")+
        // 系统提示词注入（嘱咐）
        '<details id="advbox-inj"'+injOpenAttr()+' style="margin-top:14px;padding-top:12px;border-top:1px solid var(--line2)"><summary style="cursor:pointer;font-size:12.5px;font-weight:600;color:var(--ink)">系统提示词注入（嘱咐）</summary>'+
          '<div class="hint" style="margin:10px 0 2px">把一段固定的话拼进上游请求的 system 消息末尾（没 system 就新建一条插最前）。客户端看不到、不写历史、不落盘。'+
            '全局预设：打开开关、写了字才生效；每个组在路由组卡片的「基本」段里单独开关、单独写话（写了就完全顶替预设，留空则回落预设）。'+
            '组开关关＝一个字不发。全局预设开关关掉只影响预设本身，组框里写了字的组照发。'+
            '单次最多 2000 字（system 在超长裁剪时一条不丢，太长会把对话历史挤掉）。测速 / 页面测试不注入；DSML 唤醒沿用同一对话里的注入。'+
            '组名变了该组的行自动消失，保存时自动清理。'+
            '「暴露给下游」开关只管下游拉模型列表时看没看见这一组；关掉后按正确模型名照样能调用（子组的暴露与否看子组自己）。'+
          '</div>'+
          '<div class="swrow"><div class="txt"><b>全局预设开关</b><span>总闸。关掉后预设不发，但组里自己写了字的组照发</span></div>'+
            '<label class="sw"><input type="checkbox" '+P("system_inject","on")+'" '+(c.system_inject&&c.system_inject.on?"checked":"")+'><i></i></label></div>'+
          '<div style="padding:6px 0 12px"><div class="t"><b>预设文案</b><span>组没自己写话时用这个。可改，改完保存即时生效</span></div>'+
            '<div class="flexrow" style="margin-top:8px;align-items:flex-start">'+
              '<textarea class="inp ta" '+P("system_inject","text")+' maxlength="2000">'+
                esc(c.system_inject&&c.system_inject.text?c.system_inject.text:"")+'</textarea>'+
              '<button class="btn op" data-act="reset-sys-inject" title="把预设文案填回出厂推荐值">恢复默认</button>'+
            '</div></div>'+
          '<div class="hint" style="margin-top:10px">每个组自己的开关、暴露开关和嘱咐，挪到「路由组」页卡片的「基本」段了——跟组摆在一起，改哪个组不会看错行。</div>'+
        '</details>'+
        // 失败冷却：按类型三格 × 6 类，一屏塞不下，再折一层
        '<details id="advbox-cd"'+cdOpenAttr()+' style="margin-top:14px;padding-top:12px;border-top:1px solid var(--line2)"><summary style="cursor:pointer;font-size:12.5px;font-weight:600;color:var(--ink)">各种失败分别歇多久</summary>'+
          '<div class="hint" style="margin:10px 0 2px">按失败类型分别设置。起始＝第一次冷却多久，之后每多失败一次乘一次倍数，封顶是不管多少次都不超过这个值。</div>'+
          '<div style="margin:0 0 8px"><button class="btn sm op" data-act="reset-cooldown" title="把上面 7 类×3 格全部填回出厂推荐值（不影响「单独给某个模型设冷却」那几条）">全部恢复默认</button></div>'+
          cdRow("risk","风控 / 账号被限","上游说账号违规、被封、被限制。等再久也不会自己好，要么换家、要么去申诉")+
          cdRow("quota","额度用完 / 429","上游说你没额度了")+
          cdRow("auth","密钥不对 / 401、403","换 key 之前怎么试都没用")+
          cdRow("transient","网络 / 5xx","连不上、超时、上游 500")+
          cdRow("missing","模型没了 / 404","下架了、拼错了、地址多写一层")+
          cdRow("request","请求被拒 / 400","上游不收这个请求，比如参数它不认")+
          cdRow("other","其它","返回看不懂的东西、说不清的错误")+
        '</details>'+

      '</div></details></div></div>';

  h+='<div class="card" data-oc="出厂值对照"><div class="card-h"><b>出厂值对照</b>'+'<span class="grow"></span>'+
      (diffs.length?'<span class="tag warn">'+diffs.length+' 项和出厂值不同</span>':'<span class="tag ok">和出厂值一致</span>')+
    '</div><div class="card-b">'+
    (diffs.length?
      '<div class="hint" style="margin-bottom:10px">这些项被改过。点「恢复这个」只动这一项，别的设置不碰。'+
      '单格的超时 / 冷却 / 重试不在这里——去「路由组」页每一行的「这格设置」。</div>'+
      '<div style="display:flex;flex-wrap:wrap;gap:8px">'+
      diffs.map(function(k){
        return '<span class="chip" style="cursor:default" title="出厂：'+esc(JSON.stringify(dflt[k]))+'">'+esc(k)+'：'+esc(JSON.stringify(c[k]))+
          '<button class="btn sm" style="height:20px;padding:0 6px;margin-left:6px" data-act="reset-key" data-key="'+esc(k)+'" title="把这一项填回出厂推荐值">恢复这个</button></span>';
      }).join("")+'</div>'
    :'<div class="hint">一个都没改过。</div>')+
    '</div></div>';

  h+='<div class="card" data-oc="隐私"><div class="card-h"><b>隐私</b></div><div class="card-b">'+
    '<div class="field"><label>调用记录里「问的什么」怎么显示</label>'+
      '<div class="seg">'+
        '<button data-act="seg" '+P("show_prompt")+' data-val="short" class="'+(c.show_prompt==="short"?"on":"")+'">只显示前 6 个字</button>'+
        '<button data-act="seg" '+P("show_prompt")+' data-val="full" class="'+(c.show_prompt==="full"?"on":"")+'">显示全文</button>'+
        '<button data-act="seg" '+P("show_prompt")+' data-val="off" class="'+(c.show_prompt==="off"?"on":"")+'">完全不显示</button>'+
      '</div>'+
      '<div class="hint">这张表经常被截图发出去，默认只留开头几个字。</div></div>'+
  '</div></div>';
  return h;
}

/* ---------------- 运行日志（终端镜像） ---------------- */
/* 终端里滚出来的字在网页上的镜像：只存内存、重启清空。
   渲染不走整页 innerHTML——日志是高频滚动的流，整页重绘会又卡又丢滚动位置。
   这里自己维护行 DOM，增量追加 + 跟滚。 */
function viewRawlog(){
  // 每次进页签都从头拉一遍：清屏/离开页签后序号已经推到最新，
  // 不重置的话回来是一片空白
  if(!S.rlog) S.rlog={since:0, follow:true, timer:null, rows:[], total:null, missed:0, all:[]};
  else { S.rlog.since=0; S.rlog.rows=[]; S.rlog.missed=0; }
  var rl=S.rlog||{};
  // 统计卡：这次启动一共滚了多少、内存里留着多少、现在看到的是哪一部分
  var stT=(rl.total==null?'—':(' '+rl.total+' 条'));
  var stA=(rl.all?rl.all.length:0)+' 条';
  var sum='<div class="sumstrip" data-oc="运行日志概览">'+
    '<div class="cell"><b id="rlog-sum-total">'+stT+'</b><span>本次启动滚出的</span></div>'+
    '<div class="cell"><b id="rlog-sum-all">'+stA+'</b><span>内存里留下的</span></div>'+
    '<div class="cell"><b>'+(rlogActive()?'过滤中':'全部')+'</b><span>当前显示的</span></div>'+
    '<div class="cell"><b>2 秒</b><span>自动刷新间隔</span></div>'+
  '</div>';
  // 说明条：讲清这是终端镜像、只活一份内存
  var note='<div class="note" style="margin:14px 0"><span>这里就是终端窗口里滚出来的那些字：运行日志、启动横幅、配置报错，按时间混排。'+
    '只存在<b>内存</b>里，服务一重启就清空（跟关掉终端窗口一样）。下面的过滤<b>只滤显示、不删记录</b>；往上翻会自动暂停跟随，翻回底部再继续。</span></div>';
  // 卡头：条数状态 + 清屏/跟随（条数状态由 syncRawlog 原地刷新）
  var head='<div class="card-h"><b>运行日志</b><span class="rlog-cnt" id="rlog-cnt">正在载入…</span><span class="grow"></span>'+
    '<button class="btn sm ghost" data-act="rlog-clear" title="只清网页上这一份，终端和服务器都没被清">清屏</button>'+
    '<button class="btn sm" id="rlog-follow" data-act="rlog-follow" title="新日志来了自动滚到底。往上翻会自动暂停">跟随中</button></div>';
  // 过滤条 + 只读终端区（终端区嵌在卡片里，不再是孤立一条过滤条）
  var filter='<div class="searchbar" style="margin:10px 18px 12px">'+
      '<input class="inp" data-logq value="'+esc(S.logQ||'')+'" placeholder="按关键字过滤（只滤显示，不删记录）">'+
      '<select class="inp rlog-lv" data-loglv>'+
        '<option value=""'+(S.logLv?"":" selected")+'>全部级别</option>'+
        '<option value="warn"'+(S.logLv==="warn"?" selected":"")+'>警告及以上</option>'+
        '<option value="err"'+(S.logLv==="err"?" selected":"")+'>只看报错</option>'+
      '</select>'+
      '<label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer"><input type="checkbox" data-logfail '+(S.logFail?"checked":"")+' style="accent-color:var(--brand)">只看失败</label>'+
    '</div>';
  var body='<div class="rlog" id="rlog-box"></div>';
  return '<div class="card" data-oc="运行日志">'+sum+note+head+'<div class="card-b">'+filter+body+'</div></div>';
}
/* 日志行的级别：后端只给原始文本，级别从文本里认 */
function rlogLv(r){
  var m=(r&&r.m)||"";
  if(/\b(ERROR|CRITICAL|Traceback)\b|报错|失败|异常|错误/.test(m)) return "err";
  if(/\b(WARN|WARNING)\b|警告|重试|超时/.test(m)) return "warn";
  return "";
}
/* 过滤条口径：关键字（不分大小写）· 级别 · 只看失败。纯函数，方便单测 */
function rlogMatch(r, q, lv, failOnly){
  var m=(r&&r.m)||"";
  if(q&&m.toLowerCase().indexOf(String(q).toLowerCase())<0) return false;
  var own=rlogLv(r);
  if(lv==="warn"&&own!=="warn") return false;
  if(lv==="err"&&own!=="err") return false;
  if(failOnly&&own!=="err") return false;
  return true;
}
function rlogCurFilter(){ return {q:S.logQ||"", lv:S.logLv||"", fail:!!S.logFail}; }
function rlogActive(){ var f=rlogCurFilter(); return !!(f.q||f.lv||f.fail); }
/* 过滤条件一变就整块重画：日志只在内存里，重画不丢东西 */
function rlogRerender(){
  var box=$("#rlog-box"); if(!box) return;
  var st=S.rlog||{all:[]}; var f=rlogCurFilter();
  box.innerHTML=(st.all||[]).filter(function(r){ return rlogMatch(r,f.q,f.lv,f.fail); }).map(rlogLineHtml).join("");
  box.scrollTop=box.scrollHeight;
  var cnt=$("#rlog-cnt");
  if(cnt&&rlogActive()) cnt.textContent="过滤后显示 "+box.querySelectorAll(".rw").length+" 条";
}
function rlogLineHtml(r){
  // log 行：绿色时间戳 + 正文；raw 行（横幅/多行指引）整行原样，不挂时间戳
  var lv=rlogLv(r);
  if(r.k==="raw") return '<div class="rw plain">'+esc(r.m)+'</div>';
  return '<div class="rw'+(lv?(" "+lv):"")+'"><span class="lt">['+esc(r.t)+']</span> '+esc(r.m)+'</div>';
}
function syncRawlog(){
  var box=$("#rlog-box"); if(!box) return;
  var st=S.rlog;
  // 追加前先判断「是不是本来就贴着底」：追加后 box 变长了，再看就永远不在底。
  // 之前写反了，导致往上翻也不暂停、暂停了也照样往下滚
  var nearBottom = box.scrollHeight-box.scrollTop-box.clientHeight < 40;
  if(st.rows.length){
    var f=rlogCurFilter();
    var keep=st.rows.filter(function(r){ return rlogMatch(r,f.q,f.lv,f.fail); });
    st.all=(st.all||[]).concat(st.rows);
    var frag=document.createDocumentFragment();
    keep.forEach(function(r){
      var tmp=document.createElement("div");
      tmp.innerHTML=rlogLineHtml(r);
      frag.appendChild(tmp.firstChild);
    });
    box.appendChild(frag);
    st.rows=[];
    if(st.follow && nearBottom) box.scrollTop=box.scrollHeight;
  }
  // 本地也不留无限长：后端最多 2000 条，多留一倍余量够防抖了
  if(st.all&&st.all.length>4000) st.all=st.all.slice(-4000);
  while(box.childNodes.length>4000) box.removeChild(box.firstChild);
  var cnt=$("#rlog-cnt");
  if(cnt) cnt.textContent = (st.total==null ? "" : ("本次启动共 "+st.total+" 条，内存里最多留 2000 条"))
    + (st.missed ? ("（有 "+st.missed+" 条在你没看的时候滚出去了）") : "");
  var st1=$("#rlog-sum-total"); if(st1) st1.textContent = (st.total==null?"—":(" "+st.total+" 条"));
  var st2=$("#rlog-sum-all"); if(st2) st2.textContent = ((st.all?st.all.length:0)+" 条");
  var fb=$("#rlog-follow");
  if(fb){ fb.textContent = st.follow?"跟随中":"已暂停"; fb.className="btn sm"+(st.follow?"":" ghost"); }
}
async function rawlogFetch(){
  var st=S.rlog; if(!st) return;
  try{
    var r=await fetch("/_logs?since="+st.since,{cache:"no-store"});
    var d=await r.json();
    if(!d||!d.ok) return;
    if(d.reset){
      // 服务重启过：序号从头开始，页面上的旧行已经是上一个进程的了
      var box=$("#rlog-box"); if(box) box.innerHTML="";
      st.all=[];
      st.since=0; st.missed=0;
      var again=await fetch("/_logs?since=0",{cache:"no-store"}).then(function(x){ return x.json(); });
      if(again&&again.ok) d=again;
    }
    if(d.truncated) st.missed += (d.oldest-1-st.since);
    st.since=d.last;
    st.total = d.last-d.oldest+1;
    st.rows=st.rows.concat(d.rows||[]);
    syncRawlog();
  }catch(e){ /* 服务暂时没响应，下个周期再拉 */ }
}
function startRawlog(){
  var st=S.rlog; if(!st||st.timer) return;
  var box=$("#rlog-box");
  if(box){ box.onscroll=function(){
    // 用户往上翻离底 40px 开外 → 自动暂停跟随；翻回底部 → 自动恢复
    var atEnd=box.scrollHeight-box.scrollTop-box.clientHeight<40;
    if(st.follow && !atEnd){ st.follow=false; syncRawlog(); }
    else if(!st.follow && atEnd){ st.follow=true; syncRawlog(); }
  }; }
  rawlogFetch();
  st.timer=setInterval(rawlogFetch, 2000);
}
function stopRawlog(){
  var st=S.rlog; if(st&&st.timer){ clearInterval(st.timer); st.timer=null; }
}

/* 切页时该不该停运行日志轮询：tab/jump/goto 三条切走路径共用这一处判断。
   只有真离开 rawlog 才停（点回本页签时 render 的下一拍会重新拉起）。纯函数，方便单测 */
function rlogShouldStop(prevTab, nextTab){
  return prevTab==="rawlog" && nextTab!=="rawlog";
}

/* ---------------- 数据 ---------------- */
function viewData(){
  var m=S.meta, st=S.state;
  var h='<div class="card" data-oc="配置文件"><div class="card-h"><b>配置文件</b></div><div class="card-b">'+
    '<div class="field"><label>位置</label>'+
      '<div style="display:flex;gap:8px"><input class="inp mono" readonly value="'+esc(m.path)+'">'+
      '<button class="btn" data-act="copy" data-text="'+esc(m.path)+'">复制</button></div>'+
      '<div class="hint">页面改的每一项都会写回这个文件，保存前会先原子替换，断电不会写坏。</div></div>'+
    '<div style="display:flex;gap:8px;flex-wrap:wrap">'+
      '<a class="btn" href="/_export" download="config.json">下载 config.json</a>'+
      '<button class="btn" data-act="restore" '+(m.has_backup?"":'disabled title="还没有备份：从这里保存过一次之后，才会生成"')+'>恢复上次保存前的版本</button>'+
    '</div>'+
    '<div class="note warn" style="margin-top:12px"><span><b>下载的文件里有明文密钥。</b>自己留底可以，别发到群里或传到网盘。</span></div>'+
  '</div></div>';

  h+='<div class="card" data-oc="运行状态"><div class="card-h"><b>运行状态</b></div>'+
    '<div class="card-b" data-zone="dstat">'+dataStateTableHtml()+'</div></div>';
  return h;
}
function dataStateTableHtml(){
  var st=S.state;
  return '<table><tr><th>项目</th><th>值</th></tr>'+
    '<tr><td>监听地址</td><td class="mono">127.0.0.1:'+((st&&st.port)||S.cfg.listen_port)+'</td></tr>'+
    '<tr><td>已运行</td><td>'+dur(uptimeOf(st))+'</td></tr>'+
    '<tr><td>本次启动请求</td><td>成功 '+((st&&st.stats.ok)||0)+' · 失败 '+((st&&st.stats.fail)||0)+'</td></tr>'+
    '<tr><td>路由组 / 成员</td><td>'+Object.keys(S.cfg.chains).length+' 组 / '+
      Object.keys(S.cfg.chains).reduce(function(a,g){ return a+S.cfg.chains[g].length; },0)+' 个</td></tr>'+
    '</table>';
}

/* ---------------- 结构操作 ---------------- */
function reorder(obj, oldKey, newKey){
  var out={};
  Object.keys(obj).forEach(function(k){ out[k===oldKey?newKey:k]=obj[k]; });
  return out;
}
async function renameChain(old){
  var n=await ask("改组名","引用它的别名和默认组会一起改。",old,"新的组名");
  if(!n||n===old) return;
  if(/[\/\\<>"']/.test(n)){ toast("组名不能含 / \\ < > \" ' 这些字符（空格可以）","bad"); return; }
  if(n.length>64){ toast("组名最长 64 个字","bad"); return; }
  if(S.cfg.chains[n]){ toast("已经有叫「"+n+"」的组了","bad"); return; }
  S.cfg.chains=reorder(S.cfg.chains, old, n);
  Object.keys(S.cfg.aliases).forEach(function(a){ if(S.cfg.aliases[a]===old) S.cfg.aliases[a]=n; });
  if(S.cfg.default_chain===old) S.cfg.default_chain=n;
  // 指过来的子组引用跟着改名，不留悬空引用
  Object.keys(S.cfg.chains).forEach(function(gx){
    S.cfg.chains[gx]=S.cfg.chains[gx].map(function(m){ return m==="@"+old?("@"+n):m; });
  });
  touch(); render();
}
/* ---------------- 测试 / 拉模型 ---------------- */
function testBox(g){
  var r=S.lastTest[g];
  if(!r) return "";
  if(r.pending) return '<div class="note" style="margin:10px 0">正在按顺序一个个试，可能要几十秒…</div>';
  if(r.results && r.results.length){
    var rows=r.results.map(function(x){
      if(x.skipped) return '<div class="trow tdim">'+esc(x.reason||"没测到")+'</div>';
      var head=esc(x.member)+' <span class="tag '+(x.ok?"ok":"bad")+'">'+(x.ok?("通 ✓ "+fmtMs(x.ms)):"不通 ✗")+'</span>';
      var tail="";
      if(x.cooling) tail+='<span class="why">'+esc(x.reason||"正在冷却，这次没测")+'</span>';
      else if(x.ok) tail+='<span class="why">回：'+esc(x.text||"（空）")+'</span>';
      else tail+='<span class="why" title="'+esc(x.reason||"")+'">'+esc((x.reason||"").slice(0,70))+'</span>';
      return '<div class="trow">'+head+tail+'</div>';
    }).join("");
    var head2=r.single
      ? (r.ok?'测通了 ✓':'这个成员现在不通')
      : (r.ok
          ? '按顺序测完了，第一个通的是 <b>'+esc(r.member)+'</b>，真来请求时也按这个顺序挑'
          : '按顺序测完了，一个都没通');
    return '<div class="note '+(r.ok?"":"bad")+'" style="margin:10px 0"><span>'+head2+'（'+fmtMs(r.ms)+'）</span></div>'+
      '<div class="tlist">'+rows+'</div>';
  }
  // 兼容旧结构（万一）
  var msg=r.error||"", short=msg.length>150?msg.slice(0,150)+"…":msg;
  return '<div class="note bad" style="margin:10px 0"><span title="'+esc(msg)+'">不通 ✗ '+esc(short)+'</span></div>';
}

function syncTestButtons(){
  // 「测一下」和「测速/测速度」一视同仁：测的都是磁盘上已保存的配置，
  // 有未保存改动就一起禁用（以前一个禁一个不禁，点了才报错，像不同人写的）
  [].forEach.call(document.querySelectorAll('[data-act=test],[data-act=test-one],[data-act=speed],[data-act=speed-group]'),function(x){
    if(!x.dataset.t) x.dataset.t=x.title||"";
    x.disabled=S.dirty || x.dataset.offdis==="1";
    x.title=S.dirty ? "先点「保存并生效」再测：测的是磁盘上已保存的配置"
                    : (x.dataset.offdis==="1" ? x.dataset.t : x.dataset.t);
  });
}
/* ---------------- 测速读数 ----------------
   速度＝按输出 200 token 折算的平均速度（token/s）：首字等多久 + 之后按实测
   出字速度吐 200 字要多久，两个时间加起来再除 200。首字等待算在里面、不扣掉，
   所以它回答的是"用户实际感受到的快慢"，不是"纯生成速度"。 */
function speedOf(m){
  var st=(S.state&&S.state.speed)||{};
  return st[m]||null;
}
function agoText(at){
  var d=Math.max(0,Date.now()/1000-at);
  if(d<60) return "刚刚";
  if(d<3600) return Math.round(d/60)+" 分钟前";
  if(d<86400) return Math.round(d/3600)+" 小时前";
  return Math.round(d/86400)+" 天前";
}
/* 从折算值反推"首字之后每秒吐多少 token"（只是悬停解释用）。
   折算公式是 200/(首字秒数 + 200/出字速度)，反解就得到出字速度；
   没有首字时间或读数不完整时返回 null，宁可不写也不编。 */
function genOf(tps, ttftMs){
  var t=Number(ttftMs)||0, v=Number(tps);
  if(!isFinite(v)||v<=0||t<0) return null;
  var d=200/v - t/1000;          // 折算里扣掉等首字，剩下的才是吐 200 字的时间
  if(!(d>0)) return null;
  return 200/d;
}
/* 悬停里的折算说明，例：按输出 200 token 折算：首字等 0.7 秒，之后每秒 1428 token */
function foldNote(tps, ttftMs){
  var gen=genOf(tps, ttftMs);
  if(gen===null) return "";
  return "按输出 200 token 折算：首字等 "+((Number(ttftMs)||0)/1000).toFixed(1)+
    " 秒，之后每秒 "+Math.round(gen)+" token";
}
function speedTitle(v){
  if(!v) return "";
  if(v.err) return v.err;
  // 关键警示（掐断/样本太小）放最前面，别埋在读数堆里
  var warn = v.cut ? ("【"+(v.reason||"到时间被掐断")+"】\n")
           : (v.weak ? "样本太小，这个数只能参考。\n" : "");
  // 整轮耗时和 token 数缺一个，就别硬拼那句话——拼出来是
  // 「整轮 NaN 秒吐出 undefined 个 token」，比不说更糟
  var ms=Number(v.ms), tok=Number(v.tok);
  var full = isFinite(ms) && ms>0 && isFinite(tok) && tok>0;
  // 来源 → 折算 → 整轮，三行讲清这个数是怎么来的
  var s = warn + "这是手动测速测的\n";
  var fn=foldNote(v.tps, v.ttft);
  if(fn) s+=fn+"\n";
  s += full
    ? (v.est?"估算":"实测")+"：整轮 "+(ms/1000).toFixed(1)+" 秒吐出 "+tok+" 个 token（含思考 token）"
    : "这条读数不完整（缺耗时或 token 数），只能拿来看相对快慢";
  if(full && v.ttft) s+="，首字用了 "+v.ttft+" ms（思考的时间都算在里面）";
  if(v.rtok) s+="；其中思考 "+v.rtok+" token";
  else if(v.rtok_est) s+="；其中思考约 "+v.rtok_est+" token（估的）";
  if(v.think_only) s+="\n注意：这次只有思考内容、正文为空，量到的是思考速度";
  if(v.median_note) s+="\n"+v.median_note+"（不是最新一次的原始读数）";
  if(full) s+="\n"+(v.est?"上游没给 usage，按字数估的":"上游自己报的 usage");
  s+="\n测速时该成员若正被真实请求占用，读数会偏慢";
  if(v.at) s+="；"+agoText(v.at)+"测的";
  return s;
}
/* 这条快照里到底有没有「手动测速」的读数。
   注意 speed_snapshot 会给只有自动采样（真实流量）的成员造一个空壳，
   里面只有 auto、没有 tps/ms/tok——拿它画手动徽标就是那行
   「undefined tok/s」。判据只看 tps 是不是正的有限数，err/weak 另有分支。 */
function spdHas(v){
  return !!(v && !v.err && typeof v.tps==="number" && isFinite(v.tps) && v.tps>0);
}
function spdClass(v){
  if(!v) return "spd none";
  if(v.err) return "spd bad";
  if(!spdHas(v)) return "spd none";      // 只有自动读数的空壳：不画手动徽标
  if(v.weak) return "spd weak";       // 样本太小，别让它冒充准确读数
  return "spd "+(v.tps>=40?"fast":(v.tps<20?"slow":""));
}
function spdText(v){
  if(!v) return "";
  if(v.err) return "测速失败";
  if(!spdHas(v)) return "";
  // 样本太小的时候不显示数字：11000 tok/s 挂个问号还是在唬人
  if(v.weak) return "样本太小";
  return v.tps+" tok/s"+(v.think_only?"（思考）":"");
}
/* 自动测速：真实请求采样的滑动窗口读数，放在手动读数旁边。
   数据结构见后端 record_auto_sample()：只有凑满 N 次才写 tps，
   没凑够时 auto 里只有 samples 没有 tps——这时页面不显示。 */
function autoOf(m){
  var v=speedOf(m);
  if(!v||!v.auto||typeof v.auto!=="object") return null;
  if(typeof v.auto.tps!=="number"||!(v.auto.tps>0)) return null;  // 没凑满 N 次：不出读数
  return v.auto;
}
function autoSpdClass(a){
  if(!a) return "spd auto none";
  return "spd auto"+(a.est?" est":"")+(a.tps>=40?" fast":(a.tps<20?" slow":""));
}
function autoSpdText(a){
  if(!a) return "";
  return a.tps+" tok/s";      // 来源不写在数字旁：悬停里说明，样式上有 .spd.auto 区分
}
function autoSpdTitle(a){
  if(!a) return "";
  var n=a.n||10;
  var s=a.stale
    ? "这是真实请求采的（最近 "+n+" 次，平均）；近期没有新流量，这个数来自快照旧账\n"
    : "这是真实请求采的（最近 "+n+" 次，平均）\n";
  var fn=foldNote(a.tps, a.ttft);
  if(fn) s+=fn+"\n";
  var raw=Number(a.raw_tps);
  if(isFinite(raw)&&raw>0) s+="整轮平均 "+raw+" token/s（老口径：输出 token ÷ 整轮耗时）\n";
  s+=(a.est?"含估算样本：上游没给 usage 的次数按字数估的，只求比较快慢，别当精确值\n"
           :"全部来自上游 usage 的实测 token 数\n");
  s+=a.stale?"这个数是当时真实流量算出来的，最近没用它所以标为旧数据":"这个读数来自平时真实对话，不额外发请求";
  if(a.at) s+="\n"+agoText(a.at)+"更新";
  return s;
}
function concurTag(m){
  var all=(S.state&&S.state.concur)||{};
  var v=all[m]||{};
  var inf=parseInt(v.inflight,10)||0;
  var cap=parseInt(v.cap,10)||0;
  var src=v.src||"none";
  // 上限还没出来（没手填、路由也还没自学到，cap=0 即「不限」）也别整块藏掉：
  // 显示成「并发 现在几个在跑 / -」，- 就是上限未知。以前这里 return "" 直接不显示，
  // 看不出这个模型此刻到底有几个请求正打在它身上。
  if(!cap){
    var tip0="还没填/学到并发上限（空着＝不限）。现在 "+inf+" 个请求正打在它身上。";
    return '<span class="tag plain" title="'+esc(tip0)+'">'+esc("并发 "+inf+"/-")+'</span>';
  }
  var label="并发 "+inf+"/"+cap+(src==="auto"?"（自动）":"（手填）");
  var cls=(inf>=cap)?"tag warn":"tag plain";
  var tip="同时最多允许 "+cap+" 个请求打它，现在 "+inf+" 个在跑。";
  if(src==="auto") tip+="这是路由自己学到的上限（观察撞车得来，不进配置文件）。";
  if(v.why) tip+="\n学到它的原因："+v.why;
  return '<span class="'+cls+'" title="'+esc(tip)+'">'+esc(label)+'</span>';
}
/* 组卡片的并发徽标：数字是后端算好的各成员上限合计（只显示，不是组级限流）。
   和成员徽标同口径：停用的、以及正在冷却/暂让（left>0）的成员此刻一个请求都不接，
   都不算进合计；只是降权排队尾（demote>0 而 left==0）的成员照旧算（排队尾也是队里）。
   和成员徽标一样，跑满（每个计入的成员都 inflight>=cap 且 cap>0）时变黄。 */
function groupOf(g){
  var gs=(S.state&&S.state.groups)||[];
  for(var i=0;i<gs.length;i++){ if(gs[i].name===g) return gs[i]; }
  return null;
}
function groupConcurInfo(g){
  var grp=groupOf(g);
  var cc=(grp&&grp.concur)||{cap:0,unlimited:false,inflight:0};
  var inf=parseInt(cc.inflight,10)||0;
  var cap=parseInt(cc.cap,10)||0;
  var unl=!!cc.unlimited;
  var all=(grp&&grp.members?grp.members:[]).filter(function(x){ return !x.disabled; });
  var leftOf=function(x){ return parseInt(x.left,10)||0; };
  // 冷却（红）和暂让/避让（黄）都算「此刻不接请求」，不计入合计；降权排队尾的照旧算
  var cold=all.filter(function(x){ return leftOf(x)>0; });
  var live=all.filter(function(x){ return leftOf(x)<=0; });
  // 有成员不限时"组上限"这个概念不成立，也就谈不上跑满
  var full=!unl&&cap>0&&live.length>0&&live.every(function(x){
    var c=parseInt((x.concur||{}).cap,10)||0;
    var i2=parseInt((x.concur||{}).inflight,10)||0;
    return c>0&&i2>=c;
  });
  var text="并发 "+inf+"/"+(unl?"不限":cap);
  var tip=live.map(function(x){
    var c=parseInt((x.concur||{}).cap,10)||0;
    var i2=parseInt((x.concur||{}).inflight,10)||0;
    return (x.display||x.id||"")+" "+i2+"/"+(c>0?c:"不限");
  }).join("\n");
  tip+=(tip?"\n":"")+"这是各成员上限的合计，不是组级限流";
  if(cold.length){
    tip+="\n已排除冷却/暂让成员 "+cold.length+" 个（此刻不接请求）："+
      cold.map(function(x){ return (x.display||x.id||"")+"（冷却 "+leftOf(x)+" 秒）"; }).join("、");
  }
  return {cls:full?"tag warn":"tag plain", text:text, title:tip};
}
function groupConcurHtml(g){
  var i=groupConcurInfo(g);
  return '<span class="'+i.cls+'" data-gconcur="'+esc(g)+'" title="'+esc(i.title)+'">'+esc(i.text)+'</span>';
}
/* 子组那一格的并发上限：直接取现成组并发统计（就是该组计入成员的上限合计），不另写计算 */
function subConcurHtml(sub){
  var i=groupConcurInfo(sub);
  return '<span class="'+i.cls+'" data-sconcur="'+esc(sub)+'" title="这一格是子组，它的并发上限 = 组「'+esc(sub)+'」计入成员（排除停用/冷却/暂让）的并发上限合计。\n'+esc(i.title)+'">'+esc(i.text)+'</span>';
}
/* 组卡片头不在轮询重绘的分区里（只换 .card-b），所以刷新要单独戳一下 */
function refreshGroupConcur(g){
  var card=g?document.querySelector('[data-grpcard="'+CSS.escape(g)+'"]'):null;
  if(!card) return;
  var el=card.querySelector("[data-gconcur]");
  if(el){
    var i=groupConcurInfo(g);
    el.className=i.cls; el.textContent=i.text; el.title=i.title;
  }
  /* 卡片里引用了别的组做子组，它们的并发也要跟着实时刷新（复用同一份统计） */
  card.querySelectorAll("[data-sconcur]").forEach(function(el){
    var sub=el.getAttribute("data-sconcur");
    var ii=groupConcurInfo(sub);
    el.className=ii.cls; el.textContent=ii.text; el.title="这一格是子组，它的并发上限 = 组「"+sub+"」计入成员（排除停用/冷却/暂让）的并发上限合计。\n"+ii.title;
  });
}
/* 成员行只显示一个读数：真实采样优先，没有才用手动测的。
   例外：自动读数带 stale（从快照回落的旧账）而手动读数时间更新 → 显示手动的，
   否则点了「测速」按钮看起来像没反应。 */
function spdPick(m){
  var v=speedOf(m), a=autoOf(m);
  if(a){
    var manualNewer=spdHas(v)&&v.at&&a.at&&v.at>a.at;
    if(!(a.stale&&manualNewer)) return {k:"auto", a:a};
  }
  if(spdHas(v)||(v&&v.err)) return {k:"manual", v:v};
  return null;
}
function spdShownClass(p){
  return p.k==="auto"?autoSpdClass(p.a):spdClass(p.v);
}
function spdShownText(p){
  return p.k==="auto"?autoSpdText(p.a):spdText(p.v);
}
function spdShownTitle(p){
  return p.k==="auto"?autoSpdTitle(p.a):speedTitle(p.v);
}
function spdHtml(m){
  var p=spdPick(m);
  // 没有可用读数就别画数字：画出来就是「undefined tok/s」加一句「整轮 NaN 秒」
  if(!p) return '<span class="spd none" data-spd="'+esc(m)+'"></span>';
  return '<span class="'+spdShownClass(p)+'" data-spd="'+esc(m)+'" tabindex="0"'+
    ' title="'+esc(spdShownTitle(p))+'">'+esc(spdShownText(p))+'</span>';
}
/* 只改这一张卡片里的读数和置顶标签，不整页重绘——重绘会把正在填的"加成员"输入框清空 */
function refreshSpeed(g){
  var card=g?document.querySelector('[data-grpcard="'+CSS.escape(g)+'"]'):null;
  if(!card) return;
  [].slice.call(card.querySelectorAll("[data-spd]")).forEach(function(el){
    var p=spdPick(el.dataset.spd);
    if(!p){ el.className="spd none"; el.textContent=""; el.removeAttribute("title"); return; }
    el.className=spdShownClass(p);
    el.textContent=spdShownText(p);
    el.title=spdShownTitle(p);
  });
  refreshGroupConcur(g);
}
async function askSpeed(payload, btn, g, busyText){
  if(S.dirty){
    toast("先保存再测：测速用的是已保存的配置，不是你现在改的这版","bad");
    return;
  }
  var old=btn?btn.textContent:"";
  if(btn){ btn.disabled=true; btn.textContent=busyText||"测速中…"; }
  try{
    var r=await fetch("/_speed",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(payload)});
    var d=await r.json();
    if(d.speed) S.state.speed=d.speed;
    refreshSpeed(g);
    if(d.ok){
      var keys=Object.keys(d.results||{});
      if(keys.length>1){ toast(d.note||("测好了 "+keys.length+" 个成员"),"ok"); }
      else{
        var one=keys[0], r0=d.results[one];
        if(!r0) toast("测完了","ok");
        else if(r0.err) toast("没测通："+r0.err,"bad");
        else if(r0.weak) toast("测好了 "+one+"，但只吐出 "+r0.tok+" 个 token，读数只能参考","warn");
        else toast("测好了："+one+" 约 "+r0.tps+" tok/s","ok");
      }
    }else{
      toast(d.error||"一个都没测通","bad");
    }
    // 测试/测速会改健康状态，路由组页有健康徽标，增量刷一次让它跟上
    renderIfIdle();
  }catch(e){
    toast("测速请求没发出去："+(e.message||e),"bad");
  }finally{
    if(btn){ btn.disabled=false; btn.textContent=old; }
  }
}
async function testOne(g, m, btn){
  // m 是 pid 串；提示语用显示名，请求原样发（后端两个都认）
  var dn=dispName(m);
  var old=btn.textContent; btn.disabled=true; btn.textContent="测中…";
  S.busy=true;   // 测试期间让轮询让路：和 testGroup 一个待遇，别回来对同一个结果盒双写
  S.lastTest[g]={pending:true};
  var box=document.querySelector('[data-tres="'+CSS.escape(g)+'"]');
  if(box) box.innerHTML=testBox(g);
  try{
    var r=await fetch("/_test",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({group:g,member:m})});
    var d=await r.json();
    S.lastTest[g]={ok:d.ok, single:d.single, member:d.member||"", ms:d.ms||0, text:d.text||"",
                   results:d.results||[], error:d.error||""};
    if(box) box.innerHTML=testBox(g);
    toast(d.ok?(dn+" 通了；若原本在冷却，现在已经解除（下次失败会照常冷却）")
              :(dn+" 不通"+(d.results&&d.results[0]&&d.results[0].cooling?"，冷却维持原样":"")),
      d.ok?"ok":"bad",
      null, null, d.ok?"":String((d.results&&d.results[0]&&d.results[0].reason)||""));
    }catch(e){
    S.lastTest[g]={ok:false,results:[],error:String(e.message||e)};
    if(box) box.innerHTML=testBox(g);
  }finally{
    btn.disabled=false; btn.textContent=old; S.busy=false;
    // 测试会改健康状态，路由组页有健康徽标，重绘一次让它跟上。
    // 必须等 S.busy 落回 false 再调：busyNow 现在把"测试进行中"也算忙，
    // 早一步调等于什么都没刷。renderIfIdle 自己会再判一次忙，
    // 测试这几秒里用户可能拖到一半、打字到一半
    renderIfIdle();
  }
}
function sortBySpeed(g){
  var arr=S.cfg.chains[g]||[];
  // 排序用的数必须和成员行显示的是同一个（spdPick：真实采样优先、手动兜底），
  // 否则「按速度排」和眼皮底下看到的数字对不上。
  // 分层：usage 实测 > 估算 > weak > 没测过。估算和实测差着口径，混着排会把
  // 真实测的压到估算的下面；超快模型被 weak 标记后也不该垫底。
  // speed 快照的键是显示名，arr 里是 pid 串——按显示名查。
  var read=function(m){
    var p=spdPick(dispName(m));
    if(!p) return null;
    if(p.k==="auto") return {tps:p.a.tps, est:!!p.a.est, weak:false};
    return spdHas(p.v)?{tps:p.v.tps, est:!!p.v.est, weak:!!p.v.weak}:null;
  };
  var tier=function(m){
    var r=read(m);
    if(!r) return 3;
    if(r.weak) return 2;
    if(r.est) return 1;
    return 0;
  };
  var meas=arr.filter(function(m){ return tier(m)<=1; });
  if(meas.length<2){
    toast("先给至少两个成员测速度，才有得排（现在能用的读数 "+meas.length+" 个）","warn");
    return;
  }
  var idx={}; arr.forEach(function(m,i){ idx[m]=i; });
  var sorted=arr.slice().sort(function(a,b){
    var ta=tier(a), tb=tier(b);
    if(ta!==tb) return ta-tb;          // 分层在前：实测永远排在估算前面
    var ra=(ta<=1)?read(a):null, rb=(tb<=1)?read(b):null;
    var va=ra?ra.tps:-1, vb=rb?rb.tps:-1;
    if(va!==vb) return vb-va;          // 快的在前
    return idx[a]-idx[b];              // 一样快（或都没测）保持原来的先后
  });
  if(sorted.join("\u0000")===arr.join("\u0000")){
    toast("现在的顺序已经是按速度排好的了","ok");
    return;
  }
  S.cfg.chains[g]=sorted; touch(); render();
  toast("已按测速结果从快到慢重排（实测优先、估算其次；还没保存，别忘了点保存）","ok");
}
async function testGroup(g, btn){
  if(S.dirty){
    toast("先保存再测：测试用的是已保存的配置，你现在改的还没生效","bad");
    return;
  }
  S.busy=true;
  var old=btn.textContent; btn.disabled=true; btn.textContent="测试中…";
  var box=document.querySelector('[data-tres="'+CSS.escape(g)+'"]');
  S.lastTest[g]={pending:true};
  if(box) box.innerHTML=testBox(g);
  try{
    var r=await fetch("/_test",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({group:g})});
    var d=await r.json();
    S.lastTest[g]={ok:d.ok, single:d.single, member:d.member||"", ms:d.ms||0, text:d.text||"",
                   results:d.results||[], error:d.error||""};
    if(box) box.innerHTML=testBox(g);
    var failRows=(d.results||[]).filter(function(x){ return !x.ok && x.reason; });
    toast(d.ok?("通了："+dispName(d.member)+"（冷却已解除）"):
            (failRows.length===1?"不通："+dispName(failRows[0].member):"一个都没通"), d.ok?"ok":"bad",
      null, null, d.ok?"":failRows.map(function(x){ return dispName(x.member)+"："+x.reason; }).join("\n")||String(d.error||""));
    }catch(e){
    S.lastTest[g]={ok:false,error:String(e.message||e)};
    if(box) box.innerHTML=testBox(g);
  }finally{
    btn.disabled=false; btn.textContent=old; S.busy=false;
    // 同样要等 S.busy 落回 false 再刷（busyNow 现在含"测试进行中"）
    renderIfIdle();
  }
}
async function pullModels(name, btn){
  var old=btn?btn.textContent:""; if(btn){ btn.disabled=true; btn.textContent="拉取中…"; }
  try{
    var r=await fetch("/_models?provider="+encodeURIComponent(name));
    var d=await r.json();
    if(!d.ok){ toast("拉不到："+(d.error||""),"bad"); return; }
    S.models[name]=d.ids||[];
    var box=document.querySelector('[data-pm="'+CSS.escape(name)+'"]');
    if(box){
      if(!S.models[name].length){ box.innerHTML='<div class="note warn">这个地址一个模型都没返回</div>'; }
      else{
        box.innerHTML='<div class="hint" style="margin-bottom:2px">共 '+S.models[name].length+' 个，点一下复制成「'+esc(name)+'/模型」，粘到上面组里</div>'+
          S.models[name].map(function(id){
            return '<button class="chip" data-act="copy" data-text="'+esc(name+"/"+id)+'">'+esc(id)+'</button>';
          }).join("");
      }
    }
    // 路由组页正在开着的下拉立刻换上新数据并展开：
    // 以前拉完还得重新点一遍，现在拉完列表自己弹出来
    mdropForProv(name, true);
    toast("拉到 "+S.models[name].length+" 个模型");
  }catch(e){ toast("拉取失败："+(e.message||e),"bad"); }
  finally{ if(btn){ btn.disabled=false; btn.textContent=old; } }
}

/* ---------------- 模型选择下拉（自绘） ---------------- */
/* 摆放与「加入子组」下拉共用 placeDropdown，两边语义一致。 */
function mdropPlace(row){
  var inp=row.querySelector("[data-minput]");
  var panel=row.querySelector("[data-mdrop]");
  if(!inp || !panel || panel.hidden) return;
  placeDropdown(panel, inp);
}
function mdropCloseOpen(){
  var p=document.querySelector("[data-mdrop]:not([hidden])");
  if(p) mdropSet(p.closest("[data-addrow]"), false);
}
/* 页面滚动时不关下拉：按各自输入框的新位置重新摆位，模型侧与子组侧都跟着页面一起移动 */
function mdropRepositionOpen(){
  var p=document.querySelector("[data-mdrop]:not([hidden])");
  if(p) mdropPlace(p.closest("[data-addrow]"));
  var q=document.querySelector("[data-suddrop]:not([hidden])");
  if(q){ var w=q.closest("[data-subpick]"); if(w) sdropPlace(w); }
}
window.addEventListener("scroll", function(ev){
  // 面板自己 overflow:auto：滚轮翻选项、键盘 scrollIntoView 都会在面板里滚，
  // 这些不算页面滚动；只有页面/卡片本身的滚动才把开着的下拉重新摆位，不关闭
  if(ev.target && ev.target.closest && (ev.target.closest("[data-mdrop]")||ev.target.closest("[data-suddrop]"))) return;
  mdropRepositionOpen();
}, true);
window.addEventListener("resize", mdropCloseOpen);

function mdropSet(row, open){
  var panel=row.querySelector("[data-mdrop]");
  if(panel){ panel.hidden=!open; if(open) mdropPlace(row); }
}
function mdropForProv(prov, open){
  [].forEach.call(document.querySelectorAll("[data-addrow]"), function(row){
    var sel=row.querySelector("select");
    if(sel && sel.value===prov) mdropRefresh(row.dataset.addrow, open);
  });
}
function mdropRefresh(g, open){
  var row=document.querySelector('[data-addrow="'+CSS.escape(g)+'"]');
  if(!row) return;
  var panel=row.querySelector("[data-mdrop]");
  var inp=row.querySelector("[data-minput]");
  if(!panel || !inp) return;
  if(open===undefined) open=!panel.hidden;
  var prov=row.querySelector("select").value;
  var models=S.models[prov]||[];
  var q=inp.value.trim().toLowerCase();
  var inGroup={};
  // 成员串前缀是 pid，比较前先翻成显示名（下拉里选的是供应商名字）
  ((S.cfg&&S.cfg.chains[g])||[]).forEach(function(m){
    var dn=dispName(m);
    if(dn.indexOf(prov+"/")===0) inGroup[dn.slice(prov.length+1)]=1;
  });
  var h="";
  if(!prov){
    h='<div class="mh">先在上面选一个供应商</div>';
  }else if(!models.length){
    h='<div class="mh">这个供应商还没拉过模型列表。'+
      '<button class="btn sm" data-act="pull-for" data-group="'+esc(g)+'">拉一下</button></div>';
  }else{
    var list=models.filter(function(id){ return !q || id.toLowerCase().indexOf(q)>=0; });
    if(!list.length){
      h='<div class="mh">没有匹配「'+esc(inp.value.trim())+'」的（一共 '+models.length+' 个）</div>';
    }else{
      var n=Object.keys(inGroup).length;
      h='<div class="mhead">'+models.length+' 个模型，'+(q?("匹配 "+list.length+" 个"):"输入即过滤")+
        (n?" · 已在组里的标了灰":"")+'</div>'+
        list.slice(0,200).map(function(id,i){
          var dup=inGroup[id];
          return '<div class="mi'+(dup?" dup":"")+(i===0?" on":"")+'" data-mid="'+esc(id)+'">'+
            '<span class="mono">'+esc(id)+'</span>'+(dup?'<span class="tag plain">已在组里</span>':'')+'</div>';
        }).join("")+
        (list.length>200?'<div class="mh">只显示前 200 个，打几个字缩小范围</div>':'');
    }
  }
  panel.innerHTML=h;
  panel.hidden=!open;
  if(open) mdropPlace(row);
}
var MDROP_SUPPRESS=false;   // 点选后把焦点还给输入框时，focusin 会把面板又弹开——这里压一下
function mdropPick(row, id){
  var inp=row.querySelector("[data-minput]");
  MDROP_SUPPRESS=true;
  if(inp){ inp.value=id; inp.focus(); }
  mdropSet(row,false);
  setTimeout(function(){ MDROP_SUPPRESS=false; },0);
}
function mdropMove(row, d){
  var items=[].slice.call(row.querySelectorAll(".mi"));
  if(!items.length) return;
  var i=items.findIndex(function(x){ return x.classList.contains("on"); });
  var n=i<0 ? 0 : Math.min(Math.max(0, i+d), items.length-1);
  items.forEach(function(x){ x.classList.remove("on"); });
  items[n].classList.add("on");
  items[n].scrollIntoView({block:"nearest"});
}
function mdropCurrent(row){
  var on=row.querySelector(".mi.on");
  return on ? on.dataset.mid : (row.querySelector(".mi")||{}).dataset ? row.querySelector(".mi").dataset.mid : null;
}

/* ---------------- 保存 ---------------- */
function localCheck(){
  var c=S.cfg, e=[];
  if(!(c.listen_port>=1&&c.listen_port<=65535))
    e.push({msg:"监听端口要填 1~65535 的数字",tab:"settings",path:["listen_port"]});
  if(!(c.max_concurrency>=1))
    e.push({msg:"同时进行的请求数至少是 1",tab:"settings",path:["max_concurrency"]});
  var TN={queue_timeout:"排队最多等",silent_timeout:"流式首字超时",plain_first_timeout:"非流式首字超时",
          request_timeout:"单次读取超时"};
  Object.keys(TN).forEach(function(k){
    if(!(Number(c[k])>0))
      e.push({msg:TN[k]+"要大于 0 秒",tab:"settings",path:[k]});
  });
  // 整组总时限允许 0：0 = 不限（超时交给保险丝），这是刻意的，不算填错
  if(!(Number(c.chain_timeout)>=0))
    e.push({msg:"「整组总时限」填 0 表示不限，填 0 或正数都行",tab:"settings",path:["chain_timeout"]});
  var cd=c.cooldown||{};
  ["risk","quota","auth","transient","missing","request","other"].forEach(function(k){
    var v=cd[k]; if(!v) return;
    [["base","起始秒数"],["max","封顶秒数"],["mult","倍数"]].forEach(function(f){
      var x=Number(v[f[0]]);
      if(!(x>0)) e.push({msg:"冷却「"+k+"」的"+f[1]+"要大于 0",tab:"settings",path:["cooldown",k,f[0]]});
    });
    if(Number(v.max)<Number(v.base))
      e.push({msg:"冷却「"+k+"」的封顶不能比起始还短",tab:"settings",path:["cooldown",k,"max"]});
  });
  var thr=Number(c.fail_threshold);
  if(!(thr>=1&&thr<=10))
    e.push({msg:"「连续失败几次才冷却」要在 1 ~ 10 之间",tab:"settings",path:["fail_threshold"]});
  var sfs=Number(c.soft_fail_streak);
  if(!(sfs>=1&&sfs<=10))
    e.push({msg:"「连续软失败几次升级」要在 1 ~ 10 之间",tab:"settings",path:["soft_fail_streak"]});
  var sfw=Number(c.soft_streak_window);
  if(!(sfw>=30&&sfw<=21600))
    e.push({msg:"「软失败连续窗口」要在 30 ~ 21600 秒之间",tab:"settings",path:["soft_streak_window"]});
  var smt=Number(c.speed_max_tokens);
  if(!(smt>=8&&smt<=512))
    e.push({msg:"「测速请求最多输出」要在 64 ~ 512 token 之间",tab:"settings",path:["speed_max_tokens"]});
  var ir=Number(c.inline_retry);
  if(!(ir>=0&&ir<=5))
    e.push({msg:"「抖动时原地重试次数」要在 0 ~ 5 之间",tab:"settings",path:["inline_retry"]});
  var irw=Number(c.inline_retry_wait);
  if(!(irw>=0&&irw<=15))
    e.push({msg:"「原地重试间隔」要在 0 ~ 15 秒之间",tab:"settings",path:["inline_retry_wait"]});
  Object.keys(c.retry_by_member||{}).forEach(function(m){
    var v=Number(c.retry_by_member[m]);
    if(!(v>=0&&v<=5)) e.push({msg:m+" 的单独重试次数要在 0 ~ 5 之间",tab:"settings"});
  });
  Object.keys(c.cooldown_by_member||{}).forEach(function(m){
    var v=c.cooldown_by_member[m];
    if(typeof v==="object"){
      if(!(Number(v.base)>0)) e.push({msg:m+" 的单独冷却起始要大于 0",tab:"settings"});
      return;
    }
    if(!(Number(v)>=1&&Number(v)<=604800))
      e.push({msg:m+" 的单独冷却要在 1 ~ 604800 秒之间",tab:"settings"});
  });

  var pn=Object.keys(c.providers);
  if(!pn.length) e.push({msg:"至少要有一个供应商",tab:"providers"});
  pn.forEach(function(n){
    if(!n.trim()) e.push({msg:"供应商名字不能空着",tab:"providers"});
    else if(/[\/\\<>"']/.test(n)) e.push({msg:"供应商名「"+n+"」不能含 / \\ < > \" ' 这几个字符",tab:"providers"});
    else if(n.length>64) e.push({msg:"供应商名「"+n.slice(0,12)+"…」太长了（最多 64 个字）",tab:"providers"});
    var b=(c.providers[n].base||"").trim();
    if(!b) e.push({msg:"供应商「"+n+"」还没填接口地址",tab:"providers",path:["providers",n,"base"]});
    else if(!/^https?:\/\//.test(b)) e.push({msg:"供应商「"+n+"」的地址要以 http:// 或 https:// 开头",tab:"providers",path:["providers",n,"base"]});
  });
  var gn=Object.keys(c.chains);
  if(!gn.length) e.push({msg:"还没有路由组，至少建一个",tab:"chains"});
  gn.forEach(function(g){
    if(!g.trim()) e.push({msg:"组名不能空着",tab:"chains"});
    else if(/[\/\\<>"']/.test(g)) e.push({msg:"组名「"+g+"」不能含 / \\ < > \" ' 这几个字符",tab:"chains"});
    else if(g.charAt(0)==="@") e.push({msg:"组名「"+g+"」不能以 @ 开头（@ 前缀保留给子组引用用）",tab:"chains"});
    else if(g.length>64) e.push({msg:"组名「"+g.slice(0,12)+"…」太长了（最多 64 个字）",tab:"chains"});
    var ms=c.chains[g]||[];
    if(!ms.length) e.push({msg:"组「"+g+"」里一个模型都没有",tab:"chains"});
    var offl=(c.disabled&&c.disabled[g])||[];
    if(ms.length && !ms.some(function(m){ return offl.indexOf(m)<0; }))
      e.push({msg:"组「"+g+"」的成员都被停用了，至少留一个能用的（不然请求会直接报错）",
              tab:"chains", grp:g});
    var seen={};
    ms.forEach(function(m){
      // 子组引用：指向的组必须存在（成环在这里不逐个查，下面统一查一遍）
      if(m.charAt(0)==="@"){
        var sub10=m.slice(1);
        if(!sub10||!c.chains[sub10]) e.push({msg:"组「"+g+"」里的子组引用「"+m+"」不存在：先把那个组建出来，或者改掉这格引用",tab:"chains"});
        if(seen[m]) e.push({msg:"组「"+g+"」里「"+m+"」重复了",tab:"chains"});
        seen[m]=1;
        return;
      }
      // 成员串前缀是 pid：「不存在」判断按 pid 查 providers（pid 就在 providers[n].pid）
      var pid=m.indexOf("/")>=0 ? m.slice(0, m.indexOf("/")) : "";
      var ok=pid && Object.keys(c.providers).some(function(n){ return c.providers[n].pid===pid; });
      if(!m || m.indexOf("/")<0) e.push({msg:"组「"+g+"」里的「"+dispName(m)+"」要写成 供应商/模型",tab:"chains"});
      else if(!ok) e.push({msg:"组「"+g+"」里的「"+dispName(m)+"」用到了不存在的供应商",tab:"chains"});
      if(seen[m]) e.push({msg:"组「"+g+"」里「"+dispName(m)+"」重复了",tab:"chains"});
      seen[m]=1;
      });
    });
  // 子组引用不许成环：绕回自己永远展开不下去（后端保存时也会拒环）
  gn.forEach(function(g){
    if(reachGroups(g)[g]) e.push({msg:"组「"+g+"」的子组引用绕成了环（自己套自己），不许有环，去掉一些引用再保存",tab:"chains"});
  });
  Object.keys(c.aliases).forEach(function(a){
    if(!c.chains[c.aliases[a]]) e.push({msg:"别名「"+a+"」指向的组不存在",tab:"aliases"});
    // 别名跟组同名会永远命不中：解析先查组名，别名永远轮不到
    if(c.chains[a]) e.push({msg:"别名「"+a+"」跟一个路由组重名了，客户端写这个名字时永远走组、走不到别名。换个名字",tab:"aliases"});
  });
  if(c.default_chain && !c.chains[c.default_chain]) e.push({msg:"默认组指向的组不存在",tab:"aliases"});
  return e;
}
async function save(force){
  var errs=localCheck();
  if(errs.length){
    S.errors=errs; render(); window.scrollTo(0,0);
    toast("还有 "+errs.length+" 处要改","bad"); return;
  }
  // 名字还标着红（重名/非法字符）时，内存里存的是上一个合法名，
  // 现在保存会静默用旧名字——先拦下来告诉人，别让保存结果和看到的不一样
  var badnames=document.querySelectorAll("[data-provname].bad,[data-alias].bad");
  if(badnames.length){
    toast(badnames.length+" 个名字还标着红（重名或含非法字符），改对了再保存","bad");
    badnames[0].scrollIntoView({block:"center"});
    try{ badnames[0].focus({preventScroll:true}); }catch(_){ badnames[0].focus(); }
    return;
  }
  var btn=document.querySelector("#savebar [data-act=save]");
  if(S.saving) return;          // 保存已在途：再发的请求带旧 _version 必撞假冲突弹窗
  S.saving=true;
  btn.disabled=true; var old=btn.textContent; btn.textContent="保存中…";
  try{
    var payload=Object.assign({}, S.cfg);
    if(force) payload._force=true;
    else payload._version=(S.meta&&S.meta.version)||"";
    var r=await fetch("/_config",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(payload)});
    var d=await r.json();
    if(d.conflict){
      var pick=await dialog({title:"配置在别处被改过了",
        text:"磁盘上的 config.json 在你编辑期间被改过（另一个窗口，或者你手动改了文件）。保留哪一份？",
        ok:"以本页为准", extra:"载入磁盘版本", danger:true});
      if(pick==="extra"){ await loadCfg(false, true); await loadState(); render(); toast("已载入磁盘上的最新配置"); }
      else if(pick===true){ S.saving=false; await save(true); }  // 先撤守卫再递归，否则内层被吞
      return;
    }
    if(!d.ok){
      // 服务端错误是纯字符串：按关键词推断该去哪个 tab 改，「去改」才不会
      // 一律跳到运行参数页带错地方
      S.errors=(d.errors||["保存失败"]).map(function(m){
        var tab="settings";
        if(/供应商/.test(m)) tab="providers";
        else if(/组|成员|路由/.test(m)) tab="chains";
        else if(/别名/.test(m)) tab="aliases";
        return {msg:m, tab:tab};
      });
      render(); window.scrollTo(0,0);
      var full=(d.errors||["保存失败"]).join("\n");
      toast(d.errors&&d.errors.length===1?d.errors[0]:"没保存成功，有 "+(d.errors||[]).length+" 处要改",
            "bad", null, null, full);
      return;
    }
    S.errors=[]; cleanDirty();
    clearToasts("bad");        // 上一轮"还有 N 处要改"跟"已保存"同屏，看着像没存成功
    await loadCfg(); await loadState();
    var names={listen_port:"端口",max_concurrency:"并发数",open_browser:"自动开浏览器"};
    if(d.restart&&d.restart.length){
      toast("已保存 · "+d.restart.map(function(k){ return names[k]||k; }).join("、")+" 要重启后才生效","warn");
    }else{
      toast("已保存 · 已立即生效","ok");
    }
    (d.warnings||[]).forEach(function(w,i){ setTimeout(function(){ toast(w,"warn"); }, 900*(i+1)); });
    render();
  }catch(e){
    toast("保存失败："+(e.message||e),"bad");
  }finally{
    S.saving=false;
    btn.disabled=false; btn.textContent=old;
  }
}

/* ---------------- 事件 ---------------- */
/* 拖动排序交给 SortableJS（/_vendor/sortable.min.js，1.15.6 MIT）。
   手写版最大的毛病：被拖的行不跟手、落点靠一条 3px 细线猜、松手后整页重绘
   行瞬间跳位、5 秒轮询还会把拖到一半的 DOM 拆掉。库版全解决了：跟手幽灵行、
   虚线占位、其余行 animation 平滑让位、视口边缘自动滚、触屏指针自动捕获。
   这里只做三件事：给每个组的行容器建实例、拖完把顺序写回 S.cfg、
   拖拽期间让轮询别重绘（见 busyNow 里的 dragHold()）。 */
function dragHold(){
  return !!document.querySelector(".sortable-chosen,.sortable-ghost,.drag-sort-ghost") ||
         document.body.classList.contains("drag-sorting");
}
/* "拉完状态就增量刷新"的统一入口：测速/测试/冷却倒计时这些异步链路完成后
   想刷新页面，都得走这里——调用时判一次忙，loadState 回来后再判一次
   （数据在路上这几百毫秒里用户可能才抓起一行拖、才点进输入框）。
   只更新随运行态变化的分区，不整页重建。 */
function renderIfIdle(){
  loadState().then(function(){ if(!busyNow()) updateDynZones(); });
}
/* 拖完只刷新序号文字和 data-i（其他行的 HANDLER 都按 data-group/data-i 定位，
   data-i 不更新的话「停用/置顶」会点到邻居身上）。不重绘整页，避让动画才留得住。 */
function syncMemIndex(box){
  [].forEach.call(box.querySelectorAll(".mem"), function(row,i2){
    row.dataset.i=i2;
    var idx=row.querySelector(".idx");
    if(idx) idx.textContent=i2+1;
  });
}
function initSortable(){
  if(!window.Sortable) return;
  initMemSortable();
  initOutlineSortable();
}
function initMemSortable(){
  if(!window.Sortable) return;
  [].forEach.call(document.querySelectorAll("[data-grpcard] .card-b"), function(box){
    if(box.dataset.sortable==="1") return;
    box.dataset.sortable="1";
    var g=box.closest("[data-grpcard]").dataset.grpcard;
    new Sortable(box, {
      handle: ".grip",
      draggable: ".mem",
      animation: 150,
      ghostClass: "sortable-ghost",       // 原位置留下的虚线占位框
      chosenClass: "sortable-chosen",
      dragClass: "drag-sort-ghost",       // 跟手的那行
      fallbackClass: "drag-sort-ghost",   // 触屏 fallback 模式下的跟手行
      scrollSensitivity: 90,
      scrollSpeed: 14,
      onStart: function(){
        document.body.classList.add("drag-sorting");
      },
      onEnd: function(evt){
        document.body.classList.remove("drag-sorting");
        var from=evt.oldIndex, to=evt.newIndex;
        if(from===to || from==null || to==null) return;
        var arr=S.cfg && S.cfg.chains && S.cfg.chains[g];
        if(!arr || from>=arr.length) return;
        // Sortable 已经把 DOM 挪好了，只照它的新顺序把数据同步一遍
        var moved=arr.splice(from,1)[0];
        arr.splice(to,0,moved);
        syncMemIndex(box);
        S.settle=Date.now()+400;   // 落位动画还在走：给 5 秒轮询一小段静默期，别让整页重绘把动画打断
        touch();
        toast("顺序已调整，点「保存并生效」写入配置","ok",{
          label:"撤销", fn:function(){
            var arr2=S.cfg.chains[g];
            if(!arr2 || arr2[to]!==moved) return;
            arr2.splice(to,1);
            arr2.splice(from,0,moved);
            // DOM 也跟着挪回去，然后只刷序号——不整页重绘，免得行闪一下
            var rows2=box.querySelectorAll(".mem");
            var a=rows2[to], ref=rows2[from];
            if(a && ref){
              if(from<to) box.insertBefore(a, ref);
              else box.insertBefore(a, ref.nextSibling);
            }
            syncMemIndex(box);
            toast("已放回原位");
          }
        });
      }
    });
  });
}

/* ---------------- 右侧浮动目录 ----------------
   每页的卡片在渲染时标上 data-oc（目录名）。这里按 DOM 顺序生成目录条目、
   监听滚动把「我现在在哪」亮出来。点条目滚过去并闪一下（复用 .flash）。
   供应商页的条目带把手能拖：拖完把供应商卡片 DOM 也挪到一致的位置，
   新顺序写 localStorage。运行日志页是实时大表，不进目录。 */
function buildOutline(){
  var nav=document.getElementById("outline");
  if(!nav) return;
  var items=[].slice.call(document.querySelectorAll("[data-oc]"));
  if(!items.length){ nav.classList.remove("show"); nav.innerHTML=""; return; }
  var canDrag=(S.tab==="providers");
  var h='<div class="oh">本页目录</div><div class="olist">';
  items.forEach(function(el,i){
    el.dataset.oci=i;
    h+='<a data-oci="'+i+'">'+
         (canDrag && el.dataset.pvcard?'<span class="ogrip" title="按住拖动，换供应商的显示位置">⋮⋮</span>':'')+
         '<span>'+esc(el.dataset.oc)+'</span></a>';
  });
  h+='</div>';
  nav.innerHTML=h;
  nav.classList.add("show");
  syncOutline();
  initOutlineSortable();
}
/* 目录条目的 data-oci 要跟卡片在页面里的顺序一致（点目录跳转按它找卡片）。
   卡片被拖动挪位后只需按 DOM 顺序重新编号，不用重建列表——重建会让
   刚落位的条目重新播放让位动画，看起来像拖拽"弹回"了。
   目录条目顺序和卡片顺序一致（Sortable 挪目录、insertBefore 挪卡片），
   所以两边都按下标重编即可。 */
function renumberOutline(){
  [].forEach.call(document.querySelectorAll("#outline .olist a"),function(a,i){
    a.dataset.oci=i;
  });
  [].forEach.call(document.querySelectorAll("[data-oc]"),function(el,i){
    el.dataset.oci=i;
  });
}
function syncOutline(){
  var nav=document.getElementById("outline");
  if(!nav || !nav.classList.contains("show")) return;
  var links=nav.querySelectorAll(".olist a");
  var best=-1, bestTop=-Infinity;
  var line=window.innerHeight*0.35;   // 视口上 1/3 处算「正在看」的分界
  [].forEach.call(document.querySelectorAll("[data-oc]"),function(el){
    var t=el.getBoundingClientRect().top;
    if(t<=line && t>bestTop){ bestTop=t; best=+el.dataset.oci; }
  });
  if(best<0) best=0;   // 还没滚进内容，就亮第一个
  [].forEach.call(links,function(a,i2){ a.classList.toggle("on", i2===best); });
}
/* 点目录跳过去并闪一下：复用报错定位那套 .flash，不用另写一套高亮 */
document.addEventListener("click", function(ev){
  var a=ev.target.closest && ev.target.closest("#outline .olist a");
  if(!a) return;
  ev.preventDefault();
  var el=document.querySelector('[data-oc][data-oci="'+a.dataset.oci+'"]');
  if(!el) return;
  el.scrollIntoView({block:"start",behavior:"smooth"});
  el.classList.add("flash");
  setTimeout(function(){ el.classList.remove("flash"); }, 1600);
});
function initOutlineSortable(){
  var list=document.querySelector("#outline .olist");
  if(!list || !window.Sortable || S.tab!=="providers" || list.dataset.sortable==="1") return;
  list.dataset.sortable="1";
  new Sortable(list, {
    handle: ".ogrip",
    draggable: "a",
    animation: 150,
    ghostClass: "sortable-ghost",
    chosenClass: "sortable-chosen",
    onStart: function(){ document.body.classList.add("drag-sorting"); },
    onEnd: function(evt){
      document.body.classList.remove("drag-sorting");
      var from=evt.oldIndex, to=evt.newIndex;
      if(from===to || from==null || to==null) return;
      // 目录按卡片顺序生成，目录里 index 就是卡片 index
      var cards=[].slice.call(document.querySelectorAll("[data-pvcard]"));
      var moved=cards[from];
      if(!moved) return;
      var names=cards.slice();
      names.splice(to,0,names.splice(from,1)[0]);
      saveProvOrder(names.map(function(c){ return c.dataset.pvcard; }));
      // 真实卡片跟着挪到同一位置（Sortable 已经把目录里的 <a> 挪好了）。
      // 卡片没有过渡，直接搬会瞬移：目录在做 150ms 补间，正文一帧跳到位，
      // 看着就是"目录在动、内容啪一下"。先记每张卡的旧位置，搬完再把
      // 位移差用 transform 补回来过渡到 0（FLIP），和目录动画同时落定
      var before={};
      cards.forEach(function(c){ before[c.dataset.pvcard]=c.getBoundingClientRect().top; });
      var ref=cards[to];
      if(ref && to<from) moved.parentNode.insertBefore(moved, ref);
      else if(ref) moved.parentNode.insertBefore(moved, ref.nextSibling);
      [].forEach.call(document.querySelectorAll("[data-pvcard]"), function(c){
        var dy=(before[c.dataset.pvcard]||0)-c.getBoundingClientRect().top;
        if(!dy) return;
        c.style.transition="none";
        c.style.transform="translateY("+dy+"px)";
        // 强制一次回流，让起始位置生效后再开过渡
        void c.offsetHeight;
        c.style.transition="transform .15s";
        c.style.transform="";
        setTimeout(function(){ c.style.transition=""; }, 170);
      });
      renumberOutline();   // 只重排 data-oci，不重建目录列表——重建会让刚落位的 <a> 重新播放动画，看着像弹回去
      setTimeout(syncOutline, 170);   // 落位动画结束后再算"正在看"高亮：动画中矩形还在半路，立刻算等于白算
      S.settle=Date.now()+400;   // 卡片挪位的瞬间 5 秒轮询若恰好在路上，整页重绘会把刚挪的 DOM 再挪一遍，行抽一下才稳；给一小段静默期
      toast("显示位置已调整（只影响这一页的排列，不影响路由，不用保存）","ok");
    }
  });
}
window.addEventListener("scroll", function(){ syncOutline(); },{passive:true});

document.addEventListener("mousedown", function(ev){
  // 输入框已经持焦点时再点它不会触发 focusin，得靠 mousedown 把列表拉出来
  var inp0=ev.target.closest && ev.target.closest("[data-minput]");
  if(inp0) mdropRefresh(inp0.closest("[data-addrow]").dataset.addrow, true);
});
document.addEventListener("focusin", function(ev){
  if(MDROP_SUPPRESS) return;
  var inp=ev.target.closest && ev.target.closest("[data-minput]");
  if(inp) mdropRefresh(inp.closest("[data-addrow]").dataset.addrow, true);
});
// 掩码框点进去 = 要输入新密钥：解除只读、清空掩码，切回密码态打点
document.addEventListener("focusin", function(ev){
  var el=ev.target;
  if(!el || !el.dataset || el.dataset.mask!=="1" || el.dataset.unlock!=="1") return;
  el.readOnly=false;
  el.type="password";
  el.value="";
  el.placeholder="输入新密钥，留空保持不变";
  delete el.dataset.mask;
});
// 解锁后点别处：没输入就恢复掩码只读态。不然这个框永远处于「解锁中」，
// 5 秒自动刷新的 keying 判定永远命中，刷新就永久停摆了
document.addEventListener("focusout", function(ev){
  var el=ev.target;
  if(!el || !el.dataset || el.dataset.unlock!=="1" || el.dataset.mask==="1" || el.readOnly) return;
  if(el.value) return;               // 已经打了新密钥：保持解锁态，保存前不丢
  el.readOnly=true;
  el.value=el.dataset.maskv||"";
  if(el.dataset.maskv){ el.type="text"; el.dataset.mask="1"; }
  else el.type="password";
  el.placeholder="";
});
document.addEventListener("input", function(ev){
  var inp=ev.target.closest && ev.target.closest("[data-minput]");
  if(inp) mdropRefresh(inp.closest("[data-addrow]").dataset.addrow, true);
});
document.addEventListener("input", function(ev){
  var el=ev.target;
  if(el.dataset && el.dataset.alias!==undefined){
    var oldK=el.dataset.alias, newK=el.value.trim();
    var cur=S.cfg.aliases;
    if(!newK || (newK!==oldK && cur[newK])){
      // 以前这里直接吞掉：界面显示改了，内存没改，保存后名字被打回。
      el.classList.add("bad");
      el.title = !newK ? "名字不能空着" : "已经有一个同名的别名了";
      return;
    }
    el.classList.remove("bad"); el.title="";
    if(newK!==oldK){
      S.cfg.aliases=reorder(cur, oldK, newK);
      el.dataset.alias=newK;
    }
    touch(); return;
  }
  if(el.dataset && el.dataset.provname!==undefined){
    var oldP=el.dataset.provname, newP=el.value.trim();
    if(!newP || (newP!==oldP && S.cfg.providers[newP]) || /[\/\\<>"']/.test(newP) || newP.length>64){
      // 名字坏掉就先把输入框标红说清楚，内存不动：保存时不会被拒，也不会写脏
      el.classList.add("bad");
      el.title = !newP ? "名字不能空着"
        : (S.cfg.providers[newP] ? "已经有一个叫「"+newP+"」的供应商了"
        : "名字不能含 / \\ < > \" ' 这些字符，最长 64 个字");
      // 原因直接写进下面的提示行：光靠标红和悬停 title，很多人不知道哪里错了
      var hint0=el.parentElement && el.parentElement.querySelector(".hint");
      if(hint0){
        if(!hint0.dataset.orig) hint0.dataset.orig=hint0.innerHTML;
        hint0.innerHTML='<b style="color:#b45309">'+esc(el.title)+'</b>';
      }
      return;
    }
    el.classList.remove("bad"); el.title="";
    var hint1=el.parentElement && el.parentElement.querySelector(".hint");
    if(hint1 && hint1.dataset.orig){
      hint1.innerHTML=hint1.dataset.orig; delete hint1.dataset.orig;
      var code1=hint1.querySelector("code");
      if(code1 && newP!==oldP && code1.textContent.indexOf(oldP+"/")===0) code1.textContent=newP+"/";
    }
    if(newP!==oldP){
      // pid 解耦后：名字只是显示层，成员串前缀是内部 pid，改名不再动任何成员串。
      // 供应字典换成新键（顺序保留）；后端会按 pid 对上，测速/健康/历史全部不受影响
      S.cfg.providers=reorder(S.cfg.providers, oldP, newP);
      el.dataset.provname=newP;
      var card=el.closest(".card");
      if(card){
        var head=card.querySelector("[data-pvhead]");
        if(head){ head.textContent=newP; head.setAttribute("data-pvhead",newP); }
        var pre=card.querySelector(".field .hint code");
        if(pre && pre.textContent.indexOf(oldP+"/")===0) pre.textContent=newP+"/";
        [].forEach.call(card.querySelectorAll("[data-path]"),function(x){
          try{
            var pp=JSON.parse(x.dataset.path);
            if(pp[0]==="providers" && pp[1]===oldP){ pp[1]=newP; x.dataset.path=JSON.stringify(pp); }
          }catch(_){}
        });
        [].forEach.call(card.querySelectorAll("[data-name]"),function(x){
          if(x.dataset.name===oldP) x.dataset.name=newP;
        });
        [].forEach.call(card.querySelectorAll("[data-pm]"),function(x){
          if(x.dataset.pm===oldP) x.setAttribute("data-pm",newP);
        });
      }
      // 模型列表缓存和「加入行」记住的供应商也跟着改名，不然下拉里这家直接变空
      if(S.models[oldP]!==undefined){ S.models[newP]=S.models[oldP]; delete S.models[oldP]; }
      Object.keys(S.lastProv).forEach(function(g){
        if(S.lastProv[g]===oldP) S.lastProv[g]=newP;
      });
      // pid_names（pid->名字 对照表）内存里同步改：不重渲染也能正确翻译显示名
      var pn=S.meta&&S.meta.config&&S.meta.config.pid_names;
      if(pn) Object.keys(pn).forEach(function(pid){ if(pn[pid]===oldP) pn[pid]=newP; });
      touch();
    }
    return;
  }
  if(!el.dataset || el.dataset.path===undefined) return;
  var path=JSON.parse(el.dataset.path);
  var v = el.type==="checkbox" ? el.checked : el.value;
  if(el.dataset.type==="num") v = v==="" ? "" : Number(v);
  setPath(S.cfg, path, v);
  // 「暴露给下游」是数据驱动的特例：这个开关一拨，就地同步组卡上的状态胶囊和黄色警示条
  if(path[0]==="system_inject_by_chain" && path[path.length-1]==="expose") syncExpUI(path[1]);
  if(path[0]==="listen_key" && v && S.cfg.listen_key_clear){
    // 口令框重新输入了内容 = 用户反悔了清除操作：撤掉 clear 标记，
    // 否则服务端 clear 优先级最高，新口令会被静默扔掉（文案承诺过可取消）
    S.cfg.listen_key_clear=false;
  }
  if(path[path.length-1]==="key" && v){
    var p=path[1];
    if(S.cfg.providers[p]) S.cfg.providers[p].key_clear=false;
  }
  if(path[0]==="providers" && path[path.length-1]==="base") touch();
  touch();
  if(el.tagName==="SELECT"){ render(); }
});
document.addEventListener("change", function(ev){
  var el=ev.target;
  // 最近调用的「每页 N 条」：只影响这张表，不是配置，别走 touch()/保存条
  if(el.classList && el.classList.contains("pgsize")){
    var n=parseInt(el.value,10);
    S.logSize=isNaN(n)?50:n;
    S.logPage=1;          // 换每页条数后停在原页码会看到空白页，回到第一页
    render();
    return;
  }
  // 成员历史弹层里的「每页 N 条」：只影响这一个成员的历史，不是配置
  if(el.dataset && el.dataset.mhistsize!==undefined){
    if(!S.mhist) return;
    var n2=parseInt(el.value,10);
    S.mhist.size=isNaN(n2)?50:n2;
    S.mhist.page=1;
    mhistFetch(true);
    return;
  }
  if(el.tagName==="SELECT" && el.dataset.path!==undefined){
    setPath(S.cfg, JSON.parse(el.dataset.path), el.value);
    touch(); render();
  }
  // 加入行换供应商：下拉立刻换成这家供应商的（拉过的直接显示，没拉过提示去拉）
  var sel=el.closest && el.closest("[data-addrow]");
  if(sel && el.tagName==="SELECT"){
    mdropRefresh(el.closest("[data-addrow]").dataset.addrow, true);
  }
});
document.addEventListener("keydown", function(ev){
  var inp=ev.target.closest && ev.target.closest("[data-minput]");
  if(!inp) return;
  var row=inp.closest("[data-addrow]");
  var panel=row.querySelector("[data-mdrop]");
  if(!panel || panel.hidden){
    // 面板关着（选完了或没匹配项）：回车直接按「加入」——新手填完模型名
    // 本能就按回车，一点反应都没有会以为坏了
    if(ev.key==="Enter" && inp.value.trim()){
      var ab=row.querySelector('[data-act="add-member"]');
      if(ab){ ev.preventDefault(); ab.click(); }
    }
    return;
  }
  if(ev.key==="Escape"){ mdropSet(row,false); ev.stopPropagation(); return; }
  if(ev.key==="ArrowDown"){ ev.preventDefault(); mdropMove(row,1); return; }
  if(ev.key==="ArrowUp"){ ev.preventDefault(); mdropMove(row,-1); return; }
  if(ev.key==="Enter"){
    var on=row.querySelector(".mi.on");
    if(on){ ev.preventDefault(); mdropPick(row, on.dataset.mid); }
    return;
  }
});

/* Item 457 v3：暴露开关、成员行「这格设置」、日志/别名/供应商过滤条 */
document.addEventListener("change", function(ev){
  var el=ev.target;
  if(el.dataset&&el.dataset.path&&el.type==="radio"&&el.checked){
    var pr=JSON.parse(el.dataset.path);
    setPath(pr, el.value);
    touch(); render();
    return;
  }
  if(el.dataset&&el.dataset.memdet){
    var g2=el.dataset.group, m2=el.dataset.member, f2=el.dataset.memdet;
    var c2=S.cfg, v=(el.value||"").trim();
    el.classList.remove("bad");
    if(f2==="request"){
      if(v===""){
        var t2=(c2.timeout_by_member||{})[m2];
        if(t2){ delete t2.request; if(!Object.keys(t2).length) delete c2.timeout_by_member[m2]; }
      }else{
        var n2=Number(v);
        if(!(n2>0&&n2<=3600)){ el.classList.add("bad"); el.title="填 1 ~ 3600 秒"; return; }
        var tm2=c2.timeout_by_member||(c2.timeout_by_member={});
        var e2=tm2[m2]; if(!e2||typeof e2!=="object") e2={}; e2.request=n2; tm2[m2]=e2;
      }
    }else if(f2==="cooldown"){
      var cm2=c2.cooldown_by_member||(c2.cooldown_by_member={});
      if(v===""){ delete cm2[m2]; }
      else{
        var n3=Number(v);
        if(!(n3>=1&&n3<=604800)){ el.classList.add("bad"); el.title="填 1 ~ 604800 秒（7 天）"; return; }
        cm2[m2]=n3;
      }
    }else if(f2==="retry"){
      var rm2=c2.retry_by_member||(c2.retry_by_member={});
      if(v===""){ delete rm2[m2]; }
      else{
        var n4=Number(v);
        if(!(n4>=0&&n4<=5)){ el.classList.add("bad"); el.title="填 0 ~ 5 次"; return; }
        rm2[m2]=n4;
      }
    }
    touch(); render();
    return;
  }
  if(el.hasAttribute("data-loglv")){ S.logLv=el.value; rlogRerender(); return; }
  if(el.hasAttribute("data-logfail")){ S.logFail=el.checked; rlogRerender(); return; }
});
document.addEventListener("input", function(ev){
  var el=ev.target;
  if(el.hasAttribute("data-logq")){ S.logQ=el.value; rlogRerender(); return; }
  if(el.hasAttribute("data-aliasq")){ S.aliasQ=el.value; applyAliasFilter(); return; }
  if(el.hasAttribute("data-provq")){ S.provQ=el.value; applyProvFilter(); return; }
});
document.addEventListener("focusin", function(ev){
  var el=ev.target;
  if(el.hasAttribute("data-sudin")){
    var sw2=el.closest("[data-subpick]");
    if(sw2) sdropRefresh(sw2.getAttribute("data-subpick"), true);
  }
});
document.addEventListener("keydown", function(ev){
  var si=ev.target.closest&&ev.target.closest("[data-sudin]");
  if(!si) return;
  var sw=si.closest("[data-subpick]");
  if(!sw) return;
  var sg=sw.getAttribute("data-subpick");
  if(ev.key==="Escape"){
    var pp=sw.querySelector("[data-suddrop]");
    if(pp) pp.hidden=true;
    ev.stopPropagation();
    return;
  }
  if(ev.key==="ArrowDown"||ev.key==="ArrowUp"){
    ev.preventDefault();
    var pan=sw.querySelector("[data-suddrop]");
    if(pan&&pan.hidden) sdropRefresh(sg, true);
    var items=[].slice.call(sw.querySelectorAll("[data-suddrop] .mi:not(.taken)"));
    if(!items.length) return;
    var on=sw.querySelector("[data-suddrop] .mi.on");
    var idx=items.indexOf(on);
    idx=ev.key==="ArrowDown"?(idx+1)%items.length:(idx-1+items.length)%items.length;
    items.forEach(function(x){ x.classList.remove("on"); });
    items[idx].classList.add("on");
    var r=items[idx].getBoundingClientRect(), pr=pan.getBoundingClientRect();
    if(r.bottom>pr.bottom) pan.scrollTop+=r.bottom-pr.bottom;
    if(r.top<pr.top) pan.scrollTop-=pr.top-r.top;
    return;
  }
  if(ev.key==="Enter"){
    var on10=sw.querySelector("[data-suddrop] .mi.on");
    if(on10){ ev.preventDefault(); subPickAddBy(sg, on10.dataset.sval); }
    return;
  }
});
document.addEventListener("click", async function(ev){
  // 模型下拉的点选要赶在 [data-act] 分发前面：下拉项自己不带 data-act
  var mi=ev.target.closest(".mi");
  if(mi){
    var row0=mi.closest("[data-addrow]");
    if(row0){ mdropPick(row0, mi.dataset.mid); return; }
    var wrap0=mi.closest("[data-subpick]");
    if(wrap0&&mi.dataset.sval){ subPickAddBy(wrap0.getAttribute("data-subpick"), mi.dataset.sval); return; }
    return;
  }
  // 点在下拉面板外面：把开着的下拉都收起来
  if(!ev.target.closest(".mwrap")){
    [].forEach.call(document.querySelectorAll("[data-mdrop]"), function(p2){
      if(!p2.hidden) p2.hidden=true;
    });
    [].forEach.call(document.querySelectorAll("[data-suddrop]"), function(p2){
      if(!p2.hidden) p2.hidden=true;
    });
  }
  // 点菜单外面：收起所有「更多」菜单
  [].forEach.call(document.querySelectorAll("[data-more].open"), function(x){ x.classList.remove("open"); });
  var b=ev.target.closest("[data-act]"); if(!b) return;
  // 拖拽把手由自己的 pointer 逻辑处理，别当成一次点击（否则拖动后还会弹一次提示）
  if(b.dataset.act==="grip") return;
  var act=b.dataset.act, c=S.cfg;

  if(act==="logpage"){
    // 翻页：只换页码重绘这张表，不重新拉配置（正在填的表单不受影响）
    S.logPage=parseInt(b.dataset.page,10)||1;
    render();
    return;
  }
  if(act==="logopen"){
    // 点行展开/收起内部明细。键用这条记录自己的时间+成员，不用行号：
    // 轮询每 5 秒重绘，行号会漂到别人身上
    var lp=logPageState(), rr=lp.rows[parseInt(b.dataset.row,10)||0];
    if(!rr) return;
    var k=logKey(rr);
    if(S.logOpen[k]) delete S.logOpen[k]; else S.logOpen[k]=1;
    render();
    return;
  }

  if(act==="rlog-follow"){
    if(!S.rlog) return;
    S.rlog.follow=!S.rlog.follow;
    syncRawlog();
    if(S.rlog.follow){ var bx=$("#rlog-box"); if(bx) bx.scrollTop=bx.scrollHeight; }
    return;
  }
  if(act==="rlog-clear"){
    // 只清网页上这一份；后端缓冲还在，下次进页签又能拉回来
    var bx2=$("#rlog-box");
    if(bx2) bx2.innerHTML="";
    // since 不动（已经追到最新），清完之后只有新日志会进来，旧的不会被补回来
    if(S.rlog) S.rlog.rows=[];
    toast("网页上这份清掉了；之后的日志照常继续进来");
    return;
  }

  if(act==="member-history"){ openMemberHistory(b.dataset.member); return; }
  if(act==="session-history"){ openSessionHistory(b.dataset.sess); return; }
  if(act==="rawview"){ openRawView(b.dataset.rid); return; }
  if(act==="raw-close"){ closeRawView(); return; }
  if(act==="raw-copy"){ rawCopy(); return; }
  if(act==="mhist-close"){ if(S.mhist) closeMhist(); return; }
  if(act==="mhist-page"){
    if(!S.mhist) return;
    S.mhist.page=parseInt(b.dataset.page,10)||1;
    return mhistFetch(true);
  }
  if(act==="mhist-open"){
    // 弹层里点行展开/收起内部明细：键用记录自己的时间+成员，翻页不漂
    if(!S.mhist) return;
    var rr=(S.mhist.rows||[])[parseInt(b.dataset.row,10)||0];
    if(!rr) return;
    var k=mhistKey(rr);
    if(S.mhist.open && S.mhist.open[k]) delete S.mhist.open[k];
    else { if(!S.mhist.open) S.mhist.open={}; S.mhist.open[k]=1; }
    return renderMhist(false);
  }
  if(act==="liveopen"){
    // 进行中的行点开看这一次内部过了哪些模型（换人明细）。键用这行自己的 id，
    // 轮询重绘不会漂；用 liveRowHtml 直接替换这一行所在的 tbody，不惊动整表。
    var lid=b.dataset.lid||"";
    if(!lid) return;
    if(Live.open[lid]) delete Live.open[lid]; else Live.open[lid]=1;
    // 别走 Zones.update("logcard")：手风琴展开态存在 Live 里、不在 logCardHtml
    // 生成的字符串里，那张表 HTML 没变会被去重跳过、白刷一次。直接让 fill 按新签名重画 tbody。
    Live.fill(); Live.tick();
    return;
  }
  if(act==="livecut"){
    // 手动切断（Item 518）：让网关把这条进行中的调用停掉。防重复点：
    // 点完置灰改文案；调用已结束（行已刷新消失）就什么都不做。
    var lid=b.dataset.lid||"";
    if(!lid||b.dataset.lidcut) return;
    b.dataset.lidcut="1";
    var oldTxt=b.textContent; b.disabled=true; b.textContent="切断中…";
    try{
      var rr=await fetch("/_live_cut",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({id:lid})});
      var dd=await rr.json();
      if(dd.ok) toast("已切断这条调用","ok");
      else{ toast((dd.errors&&dd.errors[0])||"切断失败","bad"); b.dataset.lidcut=""; b.disabled=false; b.textContent=oldTxt; }
    }catch(e){
      toast("切断失败："+e,"bad"); b.dataset.lidcut=""; b.disabled=false; b.textContent=oldTxt;
    }
    return;
  }

  if(act==="tab"||act==="jump"||act==="goto"){
    // 离开运行日志页签时停掉它的定时器。tab/jump/goto 三条切走路径都要覆盖，
    // 所以判停在切页之后：只在实际离开时停，点回本页签由 render 的 setTimeout 重新拉起
    var prevTab=S.tab, target=b.dataset.tab;
    S.tab=target;
    if(rlogShouldStop(prevTab, target)) stopRawlog();
    // 切页先用最新状态渲染：不拉的话冷却/测速徽标还是上一个 5 秒周期的旧数据
    await loadState();
    render(); window.scrollTo(0,0);
    // 切到「组」页立刻问一次进行中，不然最多要等 2 秒才看到 🔴 行
    if(S.tab==="chains" && Live.started) Live.fetch();
    var pg=b.dataset.grp;
    if(pg){
      // 组级错误（比如整组被停用）没有具体输入框可指，滚到那张卡片上闪一下
      var card=document.querySelector('[data-grpcard="'+CSS.escape(pg)+'"]');
      if(card){
        card.scrollIntoView({block:"center"});
        card.classList.add("flash");
        setTimeout(function(){ card.classList.remove("flash"); }, 2400);
      }
      return;
    }
    var pj=b.dataset.path;
    if(pj){
      var want=JSON.stringify(JSON.parse(pj));
      var hit=[].slice.call(document.querySelectorAll("[data-path]")).filter(function(x){
        return x.dataset.path===want;
      })[0];
      if(hit){
        hit.scrollIntoView({block:"center"});
        try{ hit.focus({preventScroll:true}); }catch(_){ hit.focus(); }
        hit.classList.add("bad");
        setTimeout(function(){ hit.classList.remove("bad"); }, 2400);
      }
    }
    return;
  }
  if(act==="show-err"){ showErrBox(); return; }
  if(act==="discard"){
    if(!await confirmBox("放弃改动？","这次改的内容会全部丢掉，回到保存前的状态。","放弃改动",true)) return;
    await loadCfg(false, true); render(); return;
  }
  if(act==="save"){ save(); return; }
  if(act==="copy"){
    var t=b.dataset.text;
    var okc=false;
    try{ await navigator.clipboard.writeText(t); okc=true; }
    catch(e){ var ta=document.createElement("textarea"); ta.value=t; document.body.appendChild(ta);
      ta.select(); try{ okc=document.execCommand("copy"); }catch(_){} ta.remove(); }
    if(okc){
      var o=b.textContent; b.textContent="已复制"; setTimeout(function(){ b.textContent=o; },900);
    }else toast("复制失败：浏览器没给剪贴板权限，请手动选中文字复制","bad");
    return;
  }
  if(act==="copy-key"){
    fetch("/_secret?name=_listen&_="+Date.now(),{cache:"no-store"})
      .then(function(r){ return r.json(); })
      .then(async function(d){
        if(!d||!d.ok){ toast((d&&d.error)||"取不到口令","bad"); return; }
        var okc=false;
        try{ await navigator.clipboard.writeText(d.key); okc=true; }
        catch(e){ var ta=document.createElement("textarea"); ta.value=d.key; document.body.appendChild(ta);
          ta.select(); try{ okc=document.execCommand("copy"); }catch(_){} ta.remove(); }
        if(okc){
          var o=b.textContent; b.textContent="已复制"; setTimeout(function(){ b.textContent=o; },900);
        }else toast("复制失败：浏览器没给剪贴板权限。点旁边的「显示」取出明文，手动复制","bad");
      })
      .catch(function(){ toast("取不到口令","bad"); });
    return;
  }
  if(act==="test"){ if(S.dirty){ toast("先保存再测：测的是已保存的配置","bad"); return; } testGroup(b.dataset.group, b); return; }
  if(act==="speed"){
    // 子组那一行：只提示，不发请求（子组不测速，速度看它的真实成员）
    if(b.dataset.member&&b.dataset.member.charAt(0)==="@"){ toast("子组不测速，速度看成员","warn"); return; }
    if(S.dirty){ toast("先保存再测速：测的是已保存的配置","bad"); return; }
    askSpeed({member:b.dataset.member}, b, b.dataset.group, "测速中…"); return;
  }
  if(act==="test-one"){
    if(S.dirty){ toast("先保存再测：测的是已保存的配置","bad"); return; }
    var tm8=b.dataset.member;
    if(tm8&&tm8.charAt(0)==="@"){
      // 子组那一格不单独测：直接把它指向的组按独立组测一遍
      var sg8=tm8.slice(1);
      if(!S.cfg.chains[sg8]){ toast("子组「"+sg8+"」已经不存在了","bad"); return; }
      toast("直接测组「"+sg8+"」（子组那一格不单独测）");
      var card8=document.querySelector('[data-grpcard="'+CSS.escape(sg8)+'"]');
      if(card8) card8.scrollIntoView({block:"center"});
      testGroup(sg8, b); return;
    }
    testOne(b.dataset.group, tm8, b); return;
  }
  if(act==="clear-cooldown"){
    // 手动解冻：二级确认后才发；跟「测试」「测速」完全独立，不发任何上游请求
    var cm=b.dataset.member;
    if(!cm) return;
    var cn=dispName(cm);
    if(!confirm("确定取消「"+cn+"」的冷却吗？\n\n取消后新请求会立刻恢复试它，不用先测试。\n如果上游还没恢复，下次失败会按规则重新冷却。")) return;
    b.disabled=true;
    fetch("/_clear_cooldown",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({group:b.dataset.group,member:cm})})
      .then(function(r){ return r.json(); })
      .then(function(d){
        if(!d.ok){ toast("没取消成："+((d.errors||[""])[0]||"未知原因"),"bad"); return; }
        // 本地立刻把倒计时抹掉再重绘，不用等下一轮轮询才看到变化
        if(S.state) S.state.groups.forEach(function(gg){
          gg.members.forEach(function(mm){
            if(mm.id===cm){ mm.left=0; mm.cooling=false; mm.fails=0; mm.last=""; }
          });
        });
        renderIfIdle();
        toast(d.was_cooling?("已取消冷却："+cn+"，新请求会恢复试它"):(cn+" 本来就没有冷却"),"ok");
      })
      .catch(function(e2){ toast("没取消成："+(e2.message||e2),"bad"); })
      .finally(function(){ b.disabled=false; });
    return;
  }
  if(act==="speed-group"){
    if(S.dirty){ toast("先保存再测速：测的是已保存的配置","bad"); return; }
    askSpeed({group:b.dataset.group}, b, b.dataset.group, "测速中…"); return;
  }
  if(act==="sort-speed"){ sortBySpeed(b.dataset.group); return; }
  if(act==="pull-models"){ pullModels(b.dataset.name, b); return; }
  if(act==="pull-for"){
    var row=b.closest("[data-addrow]"); var sel=row.querySelector("select");
    pullModels(sel.value, b); return;
  }
  if(act==="eye"){
    var inp=b.parentElement.querySelector("input");
    var nm=b.dataset.name||"";
    if(!inp.readOnly && !inp.dataset.mask){
      // 用户已经点进框里输入新密钥（解锁时 data-mask 已删）：只切换明文/隐藏。
      // 绝不动 value——这里要是藏回掩码，用户打到一半的新密钥就被抹掉了
      var showing=inp.type==="text";
      inp.type=showing?"password":"text";
      b.textContent=showing?"显示":"隐藏";
      return;
    }
    if(inp.dataset.mask==="1"){
      // 掩码态：向后端取完整密钥明文展示（框还是只读，看不会碰坏）
      fetch("/_secret?name="+encodeURIComponent(nm||"_listen")+"&_="+Date.now(),{cache:"no-store"})
        .then(function(r){ return r.json(); })
        .then(function(d){
          if(!d||!d.ok){ toast(((d&&d.error)||"取不到密钥")+"（如果刚改过供应商名，先点「保存并生效」再取）","bad"); return; }
          inp.value=d.key; inp.type="text"; delete inp.dataset.mask;
          b.textContent="隐藏";
          // 之前点过「清除」的，取出完整密钥等于反悔：取消清除意图
          if(nm==="_listen"){
            if(S.cfg.listen_key_clear){ S.cfg.listen_key=d.key; S.cfg.listen_key_clear=false; touch(); toast("已恢复口令，保存后生效","ok"); }
          }else if(nm){
            var pc=S.cfg.providers[nm];
            if(pc && pc.key_clear){ pc.key=d.key; pc.key_clear=false; touch(); toast("已恢复密钥，保存后生效","ok"); }
          }
        })
        .catch(function(){ toast("取不到密钥","bad"); });
      return;
    }
    // 真值展示态 → 藏回掩码（或没设过密钥就回空白密码框）
    inp.value=inp.dataset.maskv||"";
    if(inp.dataset.maskv){ inp.dataset.mask="1"; inp.type="text"; }
    else inp.type="password";
    inp.readOnly=true;                 // 藏回掩码=回到只读态，不然掩码文本会被当成新密钥输进去
    inp.placeholder="";
    b.textContent="显示";
    return;
  }
  if(act==="clear-key"){
    var n=b.dataset.name;
    if(!await confirmBox("清除「"+n+"」的密钥？","保存后这个供应商就没密钥了，请求会被上游拒。重新输入密钥、或在保存前点「放弃改动」都能取消。","清除",true)) return;
    c.providers[n].key_clear=true; c.providers[n].key="";
    touch(); render(); toast("保存后清除（重新输入密钥可取消）","warn"); return;
  }
  if(act==="clear-key2"){
    if(!await confirmBox("清除接口口令？","保存后客户端不用口令也能调这个服务（局域网里谁都能用）。重新输入口令、或在保存前放弃改动都能取消。","清除",true)) return;
    c.listen_key_clear=true; c.listen_key="";
    touch(); render(); toast("保存后清除口令（重新输入可取消）","warn"); return;
  }
  if(act==="seg"){
    setPath(c, JSON.parse(b.dataset.path), b.dataset.val);
    touch(); render(); return;
  }
  if(act==="reset"){
    c[b.dataset.key]=S.meta.defaults[b.dataset.key];
    touch(); render(); return;
  }
  if(act==="reset-cooldown"){
    var cdd=S.meta.cooldown_defaults;
    if(!cdd){ toast("这版服务端没带冷却出厂值，重启一下服务再来","bad"); return; }
    // 只填回 7 类 × 3 格；「单独给某个模型设冷却」那几条原样留着
    var nb={};
    Object.keys(cdd).forEach(function(k){ nb[k]={base:cdd[k].base,max:cdd[k].max,mult:cdd[k].mult}; });
    c.cooldown=nb;
    touch(); render();
    toast("冷却时长已全部填回推荐值 · 保存后生效","ok");
    return;
  }
  if(act==="reset-sys-inject"){
    var defText=S.meta.system_inject_default_text||"";
    if(!defText){ toast("这版服务端没带预设默认文案，重启一下服务再来","bad"); return; }
    if(!c.system_inject) c.system_inject={};
    c.system_inject.text=defText;
    touch(); render();
    toast("预设文案已恢复默认值 · 保存后生效","ok");
    return;
  }
  if(act==="clear-sys-inject"){
    var g=b.dataset.group;
    if(!g) return;
    var sib=c.system_inject_by_chain||{};
    if(sib[g]){
      // 只清空文案，保留开关状态
      sib[g].text="";
      c.system_inject_by_chain=sib;
      touch(); render();
      toast("已清空「"+g+"」的文案（回落预设） · 保存后生效","ok");
    }
    return;
  }
  if(act==="add-cd"){
    var sel=$("#cdsel"), secEl=$("#cdsec");
    var mm=sel?sel.value:"";
    var nn=parseInt(secEl?secEl.value:"",10);
    if(!mm){ toast("先选一个模型","bad"); return; }
    if(!(nn>=1&&nn<=604800)){ toast("填 1 ~ 604800 之间的秒数（7 天）","bad"); if(secEl) secEl.focus(); return; }
    if(!c.cooldown_by_member) c.cooldown_by_member={};
    c.cooldown_by_member[pidOf(mm)]=nn;
    touch(); render();
    toast("已给 "+mm+" 单独设成失败后固定冷却 "+nn+" 秒（不随失败次数翻倍）· 保存后生效","ok");
    return;
  }
  if(act==="del-cd"){
    if(c.cooldown_by_member) delete c.cooldown_by_member[b.dataset.member];
    touch(); render(); return;
  }
  if(act==="add-cc"){
    var csel=$("#ccsel"), cnumEl=$("#ccnum");
    var cm=csel?csel.value:"";
    var cn=parseInt(cnumEl?cnumEl.value:"",10);
    if(!cm){ toast("先选一个模型","bad"); return; }
    if(!(cn>=1&&cn<=64)){ toast("填 1 ~ 64 之间的个数","bad"); if(cnumEl) cnumEl.focus(); return; }
    if(!c.concurrency_by_member) c.concurrency_by_member={};
    c.concurrency_by_member[pidOf(cm)]=cn;
    touch(); render();
    toast("已给 "+cm+" 设成同时最多 "+cn+" 个请求 · 保存后生效","ok");
    return;
  }
  if(act==="del-cc"){
    if(c.concurrency_by_member) delete c.concurrency_by_member[b.dataset.member];
    touch(); render(); return;
  }
  if(act==="add-tm"){
    var tsel=$("#tmsel"), tnumEl=$("#tmnum");
    var tm=tsel?tsel.value:"";
    var tn=parseInt(tnumEl?tnumEl.value:"",10);
    if(!tm){ toast("先选一个模型","bad"); return; }
    if(!(tn>=1&&tn<=900)){ toast("填 1 ~ 900 之间的秒数","bad"); if(tnumEl) tnumEl.focus(); return; }
    if(!c.timeout_by_member) c.timeout_by_member={};
    // 页面只填"首字耐心"，流式和非流式都按它来（细分 request 留给人手改 config.json）
    c.timeout_by_member[pidOf(tm)]={silent:tn, plain_first:tn};
    touch(); render();
    toast("已给 "+tm+" 单独设成首字耐心 "+tn+" 秒 · 保存后生效","ok");
    return;
  }
  if(act==="del-tm"){
    if(c.timeout_by_member) delete c.timeout_by_member[b.dataset.member];
    touch(); render(); return;
  }
  if(act==="suggest-tm"){
    fetch("/_timeout_suggest",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"})
      .then(function(r){ return r.json(); })
      .then(function(j){
        var ms=(j&&j.members)||{};
        var hit=Object.keys(ms).filter(function(m){ return ms[m]&&ms[m].suggest>0; });
        if(!hit.length){ toast("调用记录里还没有「明显偏慢」的成功样本，先手动填一个吧","bad"); return; }
        if(!c.timeout_by_member) c.timeout_by_member={};
        hit.forEach(function(m){ c.timeout_by_member[pidOf(m)]={silent:ms[m].suggest, plain_first:ms[m].suggest}; });
        touch(); render();
        toast("按历史给 "+hit.length+" 个模型填了耐心值（最慢一次 "+Math.round(hit.reduce(function(a,m){ return Math.max(a,ms[m].max_ms); },0)/100)/10+" 秒）· 保存后生效","ok");
      })
      .catch(function(e){ toast("没连上服务："+e,"bad"); });
    return;
  }
  if(act==="forget-cc"){
    var fm=b.dataset.member||"";
    fetch("/_concur",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify(fm?{member:fm}:{})})
      .then(function(r){ return r.json(); })
      .then(function(j){
        toast(j&&j.msg?j.msg:"已忘掉", j&&j.ok?"ok":"bad");
        if(j&&j.ok) renderIfIdle();
      })
      .catch(function(e){ toast("没连上服务："+e,"bad"); });
    return;
  }
  if(act==="add-chain"){
    var i=1, name="新组"+i;
    while(c.chains[name]){ i++; name="新组"+i; }
    c.chains[name]=[];
    touch(); render();
    toast("已新建「"+name+"」，往里面加模型");
    return;
  }
  if(act==="del-chain"){
    var g=b.dataset.group;
    if(!await confirmBox("删除组「"+g+"」？","里面的成员配置会一起删掉，引用它的别名也会被删。","删除",true)) return;
    delete c.chains[g];
    if(c.disabled && typeof c.disabled==="object") delete c.disabled[g];
    Object.keys(c.aliases).forEach(function(a){ if(c.aliases[a]===g) delete c.aliases[a]; });
    // 别的组里把它当子组引用的格子一并去掉：组已经没了，留着引用只是悬空一格
    Object.keys(c.chains).forEach(function(gx){
      c.chains[gx]=c.chains[gx].filter(function(m){ return m!=="@"+g; });
    });
    if(c.default_chain===g) c.default_chain="";
    touch(); render(); return;
  }
  if(act==="rename-chain"){ renameChain(b.dataset.group); return; }
  if(act==="add-member"){
    var g2=b.dataset.group;
    var row=document.querySelector('[data-addrow="'+CSS.escape(g2)+'"]');
    var prov=row.querySelector("select").value;
    var model=row.querySelector("input").value.trim();
    if(!prov){ toast("先选一个供应商","bad"); return; }
    if(!model){ toast("模型名还没填","bad"); row.querySelector("input").focus(); return; }
    // 下拉/输入框里拼的是「供应商名字/模型」，进配置前翻成 pid 串
    var full=pidOf(prov+"/"+model);
    if(c.chains[g2].indexOf(full)>=0){ toast("这个模型已经在这个组里了","bad"); return; }
    c.chains[g2].push(full);
    S.lastProv[g2]=prov;
    // 先把输入框清了再重绘：重绘前的 grabTempInputs 只抓非空值，
    // 空框就不会被回填旧模型名——旧名残留会让下拉按旧名过滤，
    // 满屏"已在组里"的灰条，看着像刚才那下加入被撤销了
    var row0=document.querySelector('[data-addrow="'+CSS.escape(g2)+'"] [data-minput]');
    if(row0) row0.value="";
    touch(); render();
    var ni=document.querySelector('[data-addrow="'+CSS.escape(g2)+'"] [data-minput]');
    // 焦点回去 + 列表从头展开（输入框已清空，showing 全量列表）——
    // 以前点完加入输入框就空了，想加下一个还得再点一次"拉模型列表"；
    // 现在清空重开，接着挑就行。focus() 触发的 focusin 也会走 mdropRefresh，
    // 这行先不手动开，留给 focusin 只弹一次
    if(ni){ ni.focus(); }
    toast("已加入「"+g2+"」，可以接着挑下一个");
    return;
  }
  if(act==="addsub"){
    subPickAdd(b.dataset.group);
    return;
  }
  if(act==="setseg"){
    S.setseg=b.dataset.seg;
    render();
    return;
  }
  if(act==="gseg"){
    S.gseg[b.dataset.group]=b.dataset.seg;
    render();
    return;
  }
  if(act==="moretoggle"){
    var mw=b.closest("[data-more]");
    if(mw){
      var wasOpen=mw.classList.contains("open");
      [].forEach.call(document.querySelectorAll("[data-more].open"), function(x){ x.classList.remove("open"); });
      if(!wasOpen) mw.classList.add("open");
    }
    return;
  }
  if(act==="expjump"){
    var gj=b.dataset.group;
    S.gseg[gj]="basic";
    render();
    var cardj=document.querySelector('[data-grpcard="'+CSS.escape(gj)+'"]');
    if(cardj){
      var sw=cardj.querySelector("[data-expswrow]");
      if(sw){
        sw.scrollIntoView({block:"center"});
        sw.classList.add("flashrow");
        setTimeout(function(){ sw.classList.remove("flashrow"); },1400);
        var cb=sw.querySelector("input[type=checkbox]");
        if(cb) cb.focus();
      }
    }
    return;
  }
  if(act==="memdet"){
    var mk=b.dataset.group+"|"+b.dataset.member;
    S.memdet[mk]=!S.memdet[mk];
    render();
    return;
  }
  if(act==="memdet-clear"){
    var c9=S.cfg, g10=b.dataset.group, m10=b.dataset.member, f10=b.dataset.field;
    var tmo=(c9.timeout_by_member||{})[m10]||{};
    if(f10==="request"){
      delete tmo.request;
      if(!Object.keys(tmo).length) delete c9.timeout_by_member[m10];
    }else if(f10==="cooldown"){
      if(c9.cooldown_by_member) delete c9.cooldown_by_member[m10];
    }else if(f10==="retry"){
      if(c9.retry_by_member) delete c9.retry_by_member[m10];
    }
    touch(); render();
    return;
  }
  if(act==="reset-key"){
    var dflt=(S.meta&&S.meta.defaults)||{};
    if(b.dataset.key in dflt){ S.cfg[b.dataset.key]=clone(dflt[b.dataset.key]); touch(); render(); }
    return;
  }
  if(act==="goto-group"){
    var card10=document.querySelector('[data-grpcard="'+CSS.escape(b.dataset.target)+'"]');
    if(card10){
      card10.scrollIntoView({block:"center"});
      var od10=card10.style.outline;
      card10.style.outline="2px solid var(--brand)";
      setTimeout(function(){ card10.style.outline=od10; },1200);
    }
    return;
  }
  if(act==="del-member"){
    var g3=b.dataset.group, i3=+b.dataset.i;
    var item=c.chains[g3][i3]; if(item===undefined) return;
    var emptied3=c.chains[g3].length===1;
    if(item.charAt(0)==="@"){
      // 子组那一格：只删这格引用，子组本身原样保留
      var sg3=item.slice(1);
      if(!await confirmBox("从「"+g3+"」移除子组引用「"+sg3+"」？",
          "只移除这一格引用：「"+g3+"」不再从这格调它；子组「"+sg3+"」本身原样保留（照样能被直接调用，也照样能被别的组引用）。保存前可撤销。",
          "移出", emptied3))
        return;
      c.chains[g3].splice(i3,1);
      touch(); render();
      toast(emptied3?("已移除，组「"+g3+"」现在空了"):("已从「"+g3+"」移除子组引用「"+sg3+"」，组本身没变"),
        emptied3?"bad":"warn",
        {label:"撤销", fn:function(){
          var arr3=S.cfg.chains[g3];
          if(!arr3 || arr3.indexOf(item)>=0) return;
          arr3.splice(Math.min(i3,arr3.length),0,item);
          touch(); render(); toast("已放回原位");
        }});
      return;
    }
    if(!await confirmBox("从「"+g3+"」移出 "+dispName(item)+"？",
        emptied3?"这个组只剩它一个了，移出后组会变空。保存前随时可以撤销。":"移出后这个组不再把请求发给它（不动供应商本身，别的组还在用它就没影响）。保存前可撤销。",
        "移出", emptied3))
      return;
    c.chains[g3].splice(i3,1);
    touch(); render();
    toast(emptied3?("已移出 "+dispName(item)+"，组「"+g3+"」现在空了"):("已从「"+g3+"」移出 "+dispName(item)),
      emptied3?"bad":"warn",
      {label:"撤销", fn:function(){
        var arr2=S.cfg.chains[g3];
        if(!arr2 || arr2.indexOf(item)>=0) return;
        arr2.splice(Math.min(i3,arr2.length),0,item);
        touch(); render(); toast("已放回原位");
      }});
    return;
  }
  if(act==="toggle-off"){
    var g6=b.dataset.group, i6=+b.dataset.i;
    var mem6=c.chains[g6]&&c.chains[g6][i6]; if(!mem6) return;
    if(!c.disabled || typeof c.disabled!=="object" || Array.isArray(c.disabled)) c.disabled={};
    var list6=c.disabled[g6]||[];
    var k6=list6.indexOf(mem6);
    if(k6>=0){
      list6.splice(k6,1);
      if(!list6.length) delete c.disabled[g6];
      touch(); render();
      toast("已在组「"+g6+"」启用 "+dispName(mem6)+" · 点保存后生效","ok");
      return;
    }
    var left=c.chains[g6].filter(function(x){ return x!==mem6 && list6.indexOf(x)<0; });
    if(!left.length){
      toast("组「"+g6+"」只剩这一个能用的，停了就没模型可试了","bad");
      return;
    }
    list6.push(mem6); c.disabled[g6]=list6;
    touch(); render();
    toast("已在组「"+g6+"」停用 "+dispName(mem6)+" · 点保存后生效，正在跑的请求不受影响","warn");
    return;
  }
  if(act==="pin"||act==="unpin"){
    // 置顶不进配置文件，点一下就生效（重启后没到期的也会读回来）——所以这里不 touch()。
    var g5=b.dataset.group;
    var cur=((S.state&&S.state.pins)||{})[g5];
    var doPin=function(mem5, mins){
      return fetch("/_pin",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({group:g5,member:mem5,minutes:mins})})
        .then(function(r){ return r.json(); })
        .then(function(d){
          if(!d.ok){ toast((d.errors||["没成功"])[0],"bad"); return null; }
          return d;
        })
        .catch(function(e){ toast("没成功："+(e.message||e),"bad"); return null; });
    };
    if(act==="unpin"){
      await doPin(cur?cur.member:"",0); renderIfIdle();
      toast("已取消置顶","ok"); return;
    }
    var i7=+b.dataset.i, mem7=c.chains[g5]&&c.chains[g5][i7];
    if(!mem7) return;
    // pins 表里的 member 是显示名（后端翻过）；发给后端的要是 pid 串
    var dn7=dispName(mem7);
    if(cur&&cur.member===dn7){
      await doPin(mem7,0); renderIfIdle(); toast("已取消置顶","ok");
      return;
    }
    var v=await dialog({
      title:"临时置顶「"+dn7+"」",
      text:"从现在起的新请求会先试它；到期自动恢复原来的顺序。这个只存在内存里，"
          +"不会写进配置，重启服务就忘了。",
      input:"30", placeholder:"分钟数，1 ~ 1440",
      ok:"置顶",
      validate:function(val){
        if(!/^\d+$/.test(String(val||"").trim())) return "填整数分钟数，比如 30";
        var n=parseInt(val,10);
        if(n<1) return "要填 1 ~ 1440 的整数分钟（取消置顶用成员行上的按钮）";
        if(n>1440) return "最多 1440 分钟（一天），再长请直接改配置里的顺序";
        return "";
      }
    });
    if(v===null) return;
    var mins=parseInt(v,10);
    var res=await doPin(mem7,mins);
    if(!res) return;
    renderIfIdle();
    // 用服务端算出来的剩余时间说话，避免"我填 2000 分钟，它其实只认 1440"
    var left=res.pins&&res.pins[g5]?res.pins[g5].left:mins*60;
    // 这里必须明说"不用保存"：页面顶部有保存条，凡是改了什么都会亮起来；
    // 置顶偏不亮，人就会以为没生效、一直找保存按钮。
    toast("已置顶 "+dn7+"，"+dur(left)+"后自动取消。已立即生效，不用点保存（置顶只存内存里，重启服务就恢复原顺序）","ok",
      {label:"取消置顶", fn:function(){
        doPin(mem7,0).then(function(){ renderIfIdle(); });
      }});
    return;
  }
  if(act==="add-provider"){
    var k=1, nm="供应商"+k;
    while(c.providers[nm]){ k++; nm="供应商"+k; }
    c.providers[nm]={base:"",key:"",label:"",key_set:false,key_clear:false};
    touch(); render(); toast("填好地址和密钥，再保存");
    return;
  }
  if(act==="del-provider"){
    var n2=b.dataset.name;
    // 成员串前缀是 pid：按这家供应商的 pid 匹配（老 pid 串兜底按名字比对）
    var pid2=(c.providers[n2]||{}).pid;
    var isMine=function(m){
      var x=m.indexOf("/")>=0?m.slice(0,m.indexOf("/")):m;
      return x===n2 || (pid2 && x===pid2);
    };
    // 有组在用的时候别把人拒之门外：直接问他要不要连成员一起删。
    // 以前只回一句"先把成员删掉"，用户得跑去每个组手动删，太折腾。
    var used=Object.keys(c.chains).filter(function(g){ return c.chains[g].some(isMine); });
    if(used.length){
      var memN=0;
      used.forEach(function(g){ memN+=c.chains[g].filter(isMine).length; });
      // 删成员可能把某些组清空。全删光就一个组都不剩了，保存会被拦，
      // 这种情况提前说清楚，别让人点了确定才发现保存不了
      var emptied=used.filter(function(g){ return c.chains[g].every(isMine); });
      if(emptied.length===Object.keys(c.chains).length){
        toast("这个供应商撑起了你所有的路由组，连成员删掉后就一个组都不剩了。先给别的组加点成员再删","bad");
        return;
      }
      var pick=await dialog({
        title:"删除供应商「"+n2+"」？",
        text:"有 "+used.length+" 个组在用它："+used.join("、")+"，共 "+memN+" 个成员。"+
             "可以连这些组的成员一起删掉（清空了的组也会一并删除），不用再跑去路由组一个个删。",
        ok:"连成员一起删", danger:true
      });
      if(!pick) return;                    // 取消 / Esc / 点遮罩
      var removed=0, gone=[];
      Object.keys(c.chains).forEach(function(g){
        var before=c.chains[g].length;
        c.chains[g]=c.chains[g].filter(function(m){ return !isMine(m); });
        removed+=before-c.chains[g].length;
        if(!c.chains[g].length) gone.push(g);
      });
      gone.forEach(function(g){
        delete c.chains[g];
        Object.keys(c.aliases).forEach(function(a){ if(c.aliases[a]===g) delete c.aliases[a]; });
        if(c.disabled) delete c.disabled[g];
        if(c.default_chain===g) c.default_chain=Object.keys(c.chains)[0]||"";
      });
      delete c.providers[n2];
      touch(); render();
      toast("已删供应商「"+n2+"」和 "+removed+" 个成员"+
        (gone.length?"，被清空的组也删了："+gone.join("、"):"")+
        "，点保存后生效", "ok");
      return;
    }
    if(!await confirmBox("删除供应商「"+n2+"」？","只是从配置里移除，不影响上游账号。","删除",true)) return;
    delete c.providers[n2]; touch(); render(); return;
  }
  if(act==="add-alias"){
    var a1="别名1", n3=1;
    while(c.aliases[a1]){ n3++; a1="别名"+n3; }
    var first=Object.keys(c.chains)[0]||"";
    if(!first){ toast("先建一个路由组","bad"); return; }
    c.aliases[a1]=first; touch(); render(); return;
  }
  if(act==="del-alias"){
    var ak=b.dataset.name, av=c.aliases[ak];
    if(!await confirmBox("删除别名「"+ak+"」？","它指向「"+esc(av)+"」。删掉后客户端里这个别名从此不再可用（组本身不受影响）。保存前可撤销。","删除",true)) return;
    delete c.aliases[ak]; touch(); render();
    toast("已删除别名「"+ak+"」","warn",{label:"撤销",fn:function(){
      if(S.cfg.aliases && S.cfg.aliases[ak]===undefined){
        S.cfg.aliases[ak]=av; touch(); render(); toast("已恢复");
      }
    }});
    return;
  }
  if(act==="restore"){
    if(!await confirmBox("恢复上一次保存前的配置？","当前的改动会丢掉，配置回到上一份。","恢复",true)) return;
    var r=await fetch("/_restore",{method:"POST"});
    var d=await r.json();
    if(!d.ok){ toast((d.errors||["恢复失败"])[0],"bad"); return; }
    await loadCfg(false, true); await loadState(); render(); toast("已恢复上一份配置","ok"); return;
  }
});

// 「高级」面板：记住用户手动选的状态。两条路都走一遍，因为这里最怕"偶发不生效"：
//   ① 点 summary 时先自己把预期状态记下（click 会冒泡，稳）；
//   ② toggle 监听兜底（toggle 不冒泡，必须挂捕获阶段）。
// 重绘时 advOpenAttr() 把 open 属性写回新的 DOM，于是它不会自己折叠。
// 「最近调用」折叠卡（logbox）同理：不托管的话 5 秒轮询一重建就自己收回去。
document.addEventListener("click", function(ev){
  var s=ev.target && ev.target.closest ? ev.target.closest("summary") : null;
  if(!s || !s.parentNode || s.parentNode.id!=="advbox") return;
  // 原生 details 是在 click 之后才切 open，所以这里记的是"点完之后应该是的"状态
  S.advOpen = !s.parentNode.open;
});
document.addEventListener("toggle", function(ev){
  var d=ev.target;
  if(d && d.id==="advbox") S.advOpen=!!d.open;
  if(d && d.id==="logbox") S.logOpenCard=!!d.open;
  if(d && d.id==="advbox-inj") S.injOpen=!!d.open;
  if(d && d.id==="advbox-cd") S.cdOpen=!!d.open;
  if(d && d.id==="advbox-cd2") S.cd2Open=!!d.open;
}, true);

document.addEventListener("keydown", function(ev){
  if((ev.ctrlKey||ev.metaKey) && ev.key==="s"){ ev.preventDefault(); if(S.dirty) save(); }
});
window.addEventListener("beforeunload", function(ev){
  if(S.dirty){ ev.preventDefault(); ev.returnValue=""; }
});

/* ---------------- 启动 ---------------- */
/* 调度器：什么时候取数、取回来干什么。
   - 每 5 秒一轮；连续失败按 5→10→20→30 秒退避，成功立刻复位；
   - 页面在后台（document.hidden）不轮询，切回前台立刻补一轮（kick）；
   - 忙（打字/拖拽/未保存/弹窗）时配置连拉都不拉，状态回来也只刷顶栏和置顶条；
   - 配置真变了（外部改文件/别的窗口保存过）才整页重建，其余一律按分区增量更新。
   运行日志页签例外：行 DOM 是增量流，它自己 2 秒拉一次，这里不插手。 */
var Sched={timer:null, fails:0, period:5000, running:false, pendingCfg:false,
  start:function(){ this.stop(); this.schedule(); },
  stop:function(){ if(this.timer){ clearTimeout(this.timer); this.timer=null; } },
  schedule:function(){
    this.stop();   // 一次只留一个定时器：kick() 或已在途的 tick 各排一个会双重触发
    var self=this;
    var ms=this.fails ? Math.min(30000, this.period*Math.pow(2,this.fails)) : this.period;
    this.timer=setTimeout(function(){ self.tick(); }, ms);
  },
  kick:function(){ this.stop(); this.tick(); },   // 切回前台：立刻补一轮
  tick:function(){
    var self=this;
    if(this.running || S.busy){ this.schedule(); return; }
    if(document.hidden){ this.schedule(); return; }
    this.running=true;
    var ok=false;
    var busy0=busyNow();
    var p = busy0 ? Promise.resolve(false)
                  : loadCfg(true).catch(function(){ return false; });
    p.then(function(cfgChanged){
      return loadState().then(function(st){ return {cfgChanged:cfgChanged, st:st}; });
    }).then(function(r){
      ok=!!r.st;
      if(r.cfgChanged) self.pendingCfg=true;
    if(S.tab==="rawlog") return;                  // 增量流自己管，别插手
    // 数据回来已经过了一段网络时间：这期间用户可能才点进输入框、才抓起一行拖，
    // 动手前再判一次忙
    var busy=busy0||busyNow();
    if(self.pendingCfg && !busy){ self.pendingCfg=false; render(); return; }
    if(busy){
      // 忙：只碰纯展示的东西。拖拽中连置顶条都别动（Sortable 手里的行引用会失效）；
      // 用户在选文字的时候也先别动（重写会清掉选区）
      if(S.tab==="chains" && !dragHold() && !selInView()){ refreshPins(); Zones.update("pins"); }
      return;
    }
      updateDynZones();
    }).catch(function(){ ok=false; }).then(function(){
      self.running=false;
      self.fails=ok?0:self.fails+1;
      self.schedule();
    });
  }
};

/* 空闲时按页签只更新"随运行态变化"的分区。
   配置驱动的结构（新增/删除组和成员、改名）不在这里——那些动作自己会 render()。 */
function updateDynZones(){
  if(!S.cfg) return;
  var any=false;
  if(S.tab==="chains"){
    any=Zones.update("stats")||any; any=Zones.update("pins")||any;
    var hm=chainHmap();   // 一轮建一次，各组分区的 render 传下去复用
    Object.keys(S.cfg.chains).forEach(function(g){
      any=Zones.update("gmem:"+g, hm)||any; any=Zones.update("gtest:"+g)||any;
      refreshGroupConcur(g);   // 组徽标在 card-h 里，不属于上面两个分区
    });
    any=Zones.update("logcard")||any;
  }else if(S.tab==="settings"){
    any=Zones.update("ccauto")||any; any=Zones.update("porthint")||any;
  }else if(S.tab==="data"){
    any=Zones.update("dstat")||any;
  }
  // 分区是整块换 innerHTML，新节点没有目录编号（data-oci 是整页渲染时按 DOM
  // 顺序发的）：不补一遍，右侧目录里「总体情况」「最近调用」点不动、滚顶也不高亮
  if(any) renumberOutline();
}

Promise.all([loadState(), loadCfg()]).then(function(){
  render();
  Sched.start();
  // 进行中的调用要自己走一条快循环（1~2 秒），跟 5 秒的常规轮询分开：
  // 常规轮询负责已完成记录/统计，这条只问「现在还有哪些在跑、到多少 token 了」。
  Live.start();
  // 冷却徽标倒计时：「冷却 45 秒」原地不动会让人以为卡住了。
  // 只改文字不动 DOM 结构，不打断输入；到 0 增量刷新把徽标换掉。
  setInterval(function(){
    var live=document.querySelectorAll("[data-coolleft]");
    if(!live.length) return;
    [].forEach.call(live,function(x){
      var left=parseInt(x.getAttribute("data-coolleft"),10)-1;
      // 避让徽标和冷却徽标共用一个倒计时，但说法不一样：
      // 一个是"不是故障，马上回来"，一个是在养伤
      var word=x.getAttribute("data-coolword")||"冷却";
      if(left>0){
        x.setAttribute("data-coolleft",left);
        x.textContent = left>=60
          ? word+" "+Math.floor(left/60)+" 分 "+(left%60)+" 秒"
          : word+" "+left+" 秒";
      }
      else x.removeAttribute("data-coolleft");
    });
    // 归零后的刷新走 renderIfIdle：loadState 在路上这几百毫秒里
    // 用户可能才抓起一行拖、才点进输入框，不重判就会打断
    if(!document.querySelector("[data-coolleft]")) renderIfIdle();
  }, 1000);
  // 后台标签页的定时器被浏览器钳到分钟级：切回来时倒计时虚高、状态发旧。
  // 一回到前台就立刻拉一轮，别让人盯着假秒数等
  document.addEventListener("visibilitychange", function(){
    if(!document.hidden){
      Sched.kick();
      // 切回来立刻问一次进行中，别等最多 2 秒才有反应
      if(Live.started) Live.fetch();
    }
  });
}).catch(function(e){
  $("#view").innerHTML='<div class="card"><div class="empty">读不到配置：'+esc(e.message||e)+'</div></div>';
});
</script>
</body>
</html>
"""
