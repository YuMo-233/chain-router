// 设置页 / 运行日志页 v3 骨架 + 子组并发徽标 前端测试（Item 457 v3 收尾）
// 跑法：node tests/测试_设置日志页.js
const fs = require('fs');
const path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'router', 'page.py'), 'utf8');
const js = src.replace(/\r\n/g, '\n');
const Q = String.fromCharCode(34);
const tag = '<script>\n' + Q + 'use strict' + Q + ';\n';
const body = js.slice(js.indexOf(tag), js.lastIndexOf('</script>'));

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? 'ok   ' : 'FAIL ') + label + (extra ? '  ' + extra : ''));
  if (!cond) failed++;
}

// ---- 页面骨架：源码里必须出现的 v3 结构件 ----
const viewSettings = js.slice(js.indexOf('function viewSettings('), js.indexOf('function viewRawlog('));
const viewRawlog = js.slice(js.indexOf('function viewRawlog('), js.indexOf('function rlogLineHtml('));

check('设置页有统计卡 sumstrip', viewSettings.indexOf('class=' + Q + 'sumstrip' + Q) >= 0);
check('设置页有说明条 note', viewSettings.indexOf('class=' + Q + 'note' + Q) >= 0);
check('设置页有「按模型单独调」卡', viewSettings.indexOf('data-oc=' + Q + '按模型单独调' + Q) >= 0);
check('设置页按模型卡有分段条 setseg', viewSettings.indexOf('data-act=' + Q + 'setseg' + Q) >= 0);
check('设置页按模型卡有分段窗格 segpane', viewSettings.indexOf('class=' + Q + 'segpane') >= 0);
check('设置页删掉独立「并发上限」卡', viewSettings.indexOf('data-oc=' + Q + '并发上限' + Q) < 0);
check('设置页删掉独立「慢模型的耐心值」卡', viewSettings.indexOf('data-oc=' + Q + '慢模型的耐心值' + Q) < 0);
check('设置页保留高级项 advbox', viewSettings.indexOf('id=' + Q + 'advbox' + Q) >= 0);
check('设置页保留出厂值对照', viewSettings.indexOf('data-oc=' + Q + '出厂值对照' + Q) >= 0);

check('日志页有统计卡 sumstrip', viewRawlog.indexOf('class=' + Q + 'sumstrip' + Q) >= 0);
check('日志页有说明条 note', viewRawlog.indexOf('class=' + Q + 'note' + Q) >= 0);
check('日志页有卡头 card-h', viewRawlog.indexOf('class=' + Q + 'card-h' + Q) >= 0);
check('日志页保留条数状态 rlog-cnt', viewRawlog.indexOf('id=' + Q + 'rlog-cnt' + Q) >= 0);
check('日志页保留过滤条 data-logq', viewRawlog.indexOf('data-logq') >= 0);
check('日志页保留只读终端 rlog-box', viewRawlog.indexOf('id=' + Q + 'rlog-box' + Q) >= 0);
check('日志页保留清屏与跟随', viewRawlog.indexOf('rlog-clear') >= 0 && viewRawlog.indexOf('rlog-follow') >= 0);
check('日志页保留重启清空说明', viewRawlog.indexOf('重启') >= 0 || viewRawlog.indexOf('清空') >= 0);

// ---- 子组并发徽标：直接接现成组并发统计，不新写计算 ----
function extract(name) {
  const i = body.indexOf(name);
  if (i < 0) throw new Error('page.py 里找不到 ' + name);
  let k = body.indexOf('{', i), depth = 0;
  for (; k < body.length; k++) {
    const ch = body[k];
    if (ch === '{') depth++;
    else if (ch === '}') { depth--; if (depth === 0) break; }
  }
  return body.slice(i, k + 1);
}
const picked = ['function esc(', 'function groupOf(', 'function groupConcurInfo(', 'function subConcurHtml('].map(extract).join('\n');
const run = new Function('S', picked + '\nreturn {groupConcurInfo, subConcurHtml};');
const S = { state: { groups: [
  { name: 'deepseek', members: [
    { display: 'deepseek-v4.1-flash-free', id: 'deepseek-v4.1-flash-free', concur: { cap: 2, inflight: 2 }, disabled: false }
  ] }
] } };
const f = run(S);
const info = f.groupConcurInfo('deepseek');
check('组并发统计照常给出读数', info.text.indexOf('并发') >= 0);
const sub = f.subConcurHtml('deepseek');
check('子组徽标带 data-sconcur', sub.indexOf('data-sconcur=' + Q + 'deepseek' + Q) >= 0);
check('子组徽标读数 == 组并发统计', sub.indexOf(info.text) >= 0);
const subNone = f.subConcurHtml('no-such-group');
check('子组徽标对不存在的组也不崩', subNone.indexOf('data-sconcur=' + Q + 'no-such-group' + Q) >= 0);
check('子组行源码接了并发徽标（且只在存在时接）', js.indexOf('(exist?subConcurHtml(sub):') >= 0);

console.log();
console.log(failed ? ('有 ' + failed + ' 项失败：') : '全部通过');
process.exit(failed ? 1 : 0);