// 运行日志页轮询接线的回归测试：钉住 e6cbfcc 删掉的那一行。
// 那次重写把 render() 的 rawlog 分支里的 setTimeout(startRawlog, 0) 删了，
// startRawlog 的定义还在但全仓再没有调用点，2 秒轮询从不启动，进页面永远是空的。
// 这里用可注入的假 fetch / 假定时器真跑一遍 rawlog 路径，断言请求确实发出去了。
// 跑法：node tests/测试_运行日志页轮询.js
const fs = require('fs');
const path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', 'router', 'page.py'), 'utf8');
const body = src.replace(/\r\n/g, '\n');
const js = body.slice(body.indexOf('<script>\n"use strict";\n'), body.lastIndexOf('</script>'));

function pick(name) {
  let i = js.indexOf('function ' + name + '(');
  if (i < 0) throw new Error('page.py 里找不到 ' + name);
  if (i > 0 && /async\s+$/.test(js.slice(i - 6, i))) i -= 6;   // async function 别把 async 丢了
  let depth = 0, started = false;
  for (let k = i; k < js.length; k++) {
    const ch = js[k];
    if (ch === '{') { depth++; started = true; }
    else if (ch === '}') {
      depth--;
      if (started && depth === 0) return js.slice(i, k + 1);
    }
  }
  throw new Error(name + ' 没闭合');
}

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? 'ok   ' : 'FAIL ') + label + (extra ? '  ' + extra : ''));
  if (!cond) failed++;
}

/* ---- 假 DOM：只需要 rawlog 路径真正碰到的那几个点 ---- */
function makeEl(tag) {
  const el = {
    tagName: tag, childNodes: [], scrollTop: 0, scrollHeight: 1000,
    clientHeight: 500, innerHTML: '', textContent: '', className: '',
    get firstChild() { return el.childNodes.length ? el.childNodes[0] : null; },
    appendChild(node) {
      if (node && node.__frag) {
        node.children.forEach(c => el.appendChild(c));
        node.children = [];
        return node;
      }
      el.childNodes.push(node);
      return node;
    },
    removeChild(node) {
      const i = el.childNodes.indexOf(node);
      if (i >= 0) el.childNodes.splice(i, 1);
      return node;
    },
    querySelectorAll() { return []; },
  };
  return el;
}
function makeBox() {
  const box = makeEl('div');
  return box;
}

/* render() 把 viewRawlog() 的 HTML 写进 #view；这里模拟「写完就有了 #rlog-box」 */
const box = makeBox();
let viewHTML = '';
const view = {
  set innerHTML(v) {
    viewHTML = v;
    if (v.indexOf('id="rlog-box"') >= 0) elements['#rlog-box'] = box;
  },
  get innerHTML() { return viewHTML; },
};
const elements = { '#rlog-box': null };
elements['#rlog-box'] = box;   // 模拟 render 已经把容器插进文档后的状态
const doc = {
  getElementById(id) { return elements['#' + id] || null; },
  querySelector(sel) { return elements[sel] || null; },
  querySelectorAll() { return []; },
  createElement(tag) {
    const el = makeEl(tag);
    Object.defineProperty(el, 'innerHTML', {
      get() { return el._html || ''; },
      set(v) { el._html = v; el.childNodes = [makeEl('div')]; },
    });
    return el;
  },
  createDocumentFragment() { return { __frag: true, children: [], appendChild(c) { this.children.push(c); } }; },
};

/* 假 fetch：记下每一次请求的 url，按 since 返回不同批次的行 */
const fetched = [];
function fakeFetch(url) {
  fetched.push(url);
  const since = parseInt(String(url).split('since=')[1], 10) || 0;
  const rows = [];
  for (let i = since + 1; i <= since + 2; i++) rows.push({ n: i, t: '10:00:0' + i, m: '日志行 ' + i, k: 'log' });
  return Promise.resolve({ json: () => Promise.resolve({ ok: true, oldest: since + 1, last: since + 2, rows }) });
}

/* 假定时器：只记下回调，测试自己决定跑不跑下一拍 */
const timers = [];
let seq = 1;
function fakeSetInterval(fn, ms) { timers.push({ fn, ms, id: seq }); return seq++; }
function fakeClearInterval(id) { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); }

const S = {
  tab: 'rawlog', errors: [], cfg: { chains: {} },
  rlog: { since: 0, follow: true, timer: null, rows: [], total: null, missed: 0, all: [] },
};

const env = new Function(
  'S', 'document', '$', 'window', 'fetch', 'setTimeout', 'setInterval', 'clearInterval',
  pick('esc') + '\n' + pick('rlogLv') + '\n' + pick('rlogMatch') + '\n' + pick('rlogCurFilter') + '\n' +
  pick('rlogLineHtml') + '\n' + pick('syncRawlog') + '\n' + pick('rawlogFetch') + '\n' +
  pick('startRawlog') + '\n' + pick('stopRawlog') + '\n' + pick('rlogShouldStop') +
  '\nreturn {startRawlog, stopRawlog, syncRawlog, rlogShouldStop};'
);
const $ = sel => (sel === '#view' ? view : (elements[sel] || null));
const api = env(S, doc, $, { scrollY: 0, innerWidth: 1200 },
               fakeFetch, (fn) => { timers.push({ fn, ms: 0, id: seq++, once: true }); return seq; },
               fakeSetInterval, fakeClearInterval);

/* ---- 0) 真跑一遍 render() 的 rawlog 路径：进页签那一刻就得排上拉取 ---- */
{
  const boxR = makeBox();
  const elementsR = {};
  const viewR = {
    set innerHTML(v) { if (v.indexOf('id="rlog-box"') >= 0) elementsR['#rlog-box'] = boxR; },
    get innerHTML() { return ''; },
  };
  const docR = {
    getElementById(id) { return elementsR['#' + id] || null; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
    createElement(t) { return makeEl(t); },
    createDocumentFragment() { return { __frag: true, children: [], appendChild(c) { this.children.push(c); } }; },
  };
  const $R = sel => (sel === '#view' ? viewR
    : ({ '#ttl': { textContent: '' }, '#sub': { textContent: '' } }[sel] || elementsR[sel] || null));
  const SR = { tab: 'rawlog', errors: [], cfg: { chains: {} },
               rlog: { since: 0, follow: true, timer: null, rows: [], total: null, missed: 0, all: [] } };
  const timersR = [];
  const envR = new Function('S', 'document', '$', 'window', 'TITLES', 'grabTempInputs', 'esc',
    'viewRawlog', 'syncRawlog', 'startRawlog', 'setTimeout',
    pick('render') + '\nreturn render;');
  const renderR = envR(SR, docR, $R, { scrollY: 0, innerWidth: 1200 },
    { rawlog: ['运行日志', 'x'], chains: ['路由组', 'y'] },
    () => ({}),
    s => s,
    () => '<div class="card"><div class="rlog" id="rlog-box"></div></div>',
    () => {},
    () => { SR.called = (SR.called || 0) + 1; },          // 冒充 startRawlog：只记被调到
    (fn, ms) => { timersR.push({ fn, ms }); return timersR.length; });
  renderR();
  check('render 的 rawlog 路径排了一次下一拍的拉取', timersR.length === 1 && timersR[0].ms === 0,
        'timers=' + timersR.length);
  check('容器先进文档，下一拍才轮到 startRawlog', !!elementsR['#rlog-box']);
  check('下一拍真的调到了 startRawlog', (timersR[0] && (timersR[0].fn(), SR.called === 1)),
        'called=' + SR.called);
}

/* ---- 1) startRawlog 一跑就发请求：这是 e6cbfcc 删掉调用点后断掉的那一环 ---- */
api.startRawlog();
check('startRawlog 会拉 /_logs', fetched.length === 1 && fetched[0].indexOf('/_logs?since=0') === 0,
      fetched.length ? String(fetched[0]) : '一次都没发');
check('startRawlog 挂了 2 秒轮询', timers.some(t => t.ms === 2000));
check('S.rlog.timer 记上了', !!S.rlog.timer);

/* ---- 2) render() 的 rawlog 分支必须真的把 startRawlog 接回调用链 ---- */
const rb = js.slice(js.indexOf('else if(S.tab==="rawlog"){'), js.indexOf('else html+=viewData();'));
check('render 的 rawlog 分支里出现 startRawlog', rb.indexOf('startRawlog') >= 0);
check('是放下一拍而不是同步调用（拿得到 #rlog-box）',
      /setTimeout\(startRawlog,\s*0\)/.test(rb), rb.trim().slice(0, 80));
check('分支里保留了 syncRawlog 的增量语义', rb.indexOf('syncRawlog()') >= 0);

/* rawlogFetch 是异步的（startRawlog 里 fire-and-forget），这里用真定时器把微任务冲干净 */
const flush = () => new Promise(r => setTimeout(r, 0));

(async () => {
  /* ---- 3) 假 fetch 有数据时，行真的进了 DOM ---- */
  await flush(); await flush(); await flush();
  check('拉回来的行进到了 st.rows / st.all', S.rlog.all.length >= 2, 'all=' + S.rlog.all.length);
  check('since 跟着推进了', S.rlog.since === 2, 'since=' + S.rlog.since);
  check('S.rlog.rows 取完后清空，攒着等下一拍', S.rlog.rows.length === 0, 'rows=' + S.rlog.rows.length);

  const tick = timers.find(t => t.ms === 2000);
  const before = fetched.length;
  tick.fn();
  await flush(); await flush(); await flush();
  check('轮询周期又发了一次 /_logs', fetched.length === before + 1 && fetched[before].indexOf('/_logs?since=2') === 0,
        String(fetched[before]));
  check('定时器仍然只有一个（startRawlog 幂等）', timers.filter(t => t.ms === 2000).length === 1,
        'count=' + timers.filter(t => t.ms === 2000).length);
  api.startRawlog();
  check('重复 startRawlog 不会挂第二个轮询', timers.filter(t => t.ms === 2000).length === 1);
  api.stopRawlog();
  check('stopRawlog 拆掉轮询', !S.rlog.timer && !timers.some(t => t.ms === 2000));

  /* ---- 4) 离开页签才停：tab/jump/goto 三条切走路径共用同一个判断 ---- */
  check('离开 rawlog 该停', api.rlogShouldStop('rawlog', 'chains') === true);
  check('离开 rawlog 到 data 也该停', api.rlogShouldStop('rawlog', 'data') === true);
  check('停在 rawlog 不停', api.rlogShouldStop('rawlog', 'rawlog') === false);
  check('本来不在 rawlog 不停', api.rlogShouldStop('settings', 'rawlog') === false);
  check('切到不认识的页也停', api.rlogShouldStop('rawlog', undefined) === true);
  const tabBranch = js.slice(js.indexOf('if(act==="tab"||act==="jump"||act==="goto"){'),
                             js.indexOf('// 切页先用最新状态渲染'));
  check('切页分支不再只认 act==="tab"', tabBranch.indexOf('act==="tab") stopRawlog') < 0);
  check('切页分支用 rlogShouldStop 判停', tabBranch.indexOf('rlogShouldStop(') >= 0 && tabBranch.indexOf('stopRawlog()') >= 0);

  console.log();
  console.log(failed ? '有 ' + failed + ' 项失败' : '全部通过');
  process.exit(failed ? 1 : 0);
})();
