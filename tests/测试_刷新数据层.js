// 页面数据刷新层的行为测试：直接从 router/page.py 抠真函数（req / applyCfg / loadCfg），
// 用桩 fetch 模拟 200/304/在途，验证"轮询绝不覆盖用户未保存的改动"这条底线。
// 跑法：node 测试_刷新数据层.js
const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(__dirname, "..", "router", "page.py"), "utf8");
const js = src.replace(/\r\n/g, "\n");
const body = js.slice(js.indexOf('<script>\n"use strict";\n'), js.lastIndexOf("</script>"));

function pick(name) {
  const i = body.indexOf(name);
  if (i < 0) throw new Error("page.py 里找不到 " + name);
  let d = 0;
  for (let k = body.indexOf("{", i); k < body.length; k++) {
    if (body[k] === "{") d++;
    else if (body[k] === "}") { d--; if (d === 0) return body.slice(i, k + 1); }
  }
  throw new Error("花括号没闭合：" + name);
}
const STALE_M = body.match(/var STALE=\{\};/);
if (!STALE_M) throw new Error("page.py 里找不到 STALE 哨兵");

// Store 用最小实现即可：put 记数据与 ETag，不给页面别的依赖开门
const harness = STALE_M[0] + "\n" +
  "var Store={cache:{},gen:0,put:function(k,d,e){" +
  "var o=this.cache[k]||(this.cache[k]={});o.data=d;o.etag=e;}};\n" +
  [pick("function clone("), pick("function req("), pick("function applyCfg("), pick("function loadCfg(")].join("\n") +
  "\nreturn {req:req, applyCfg:applyCfg, loadCfg:loadCfg, STALE:STALE, Store:Store};";

const CFG = {
  ok: true, version: "v1",
  config: { providers: { A: { key: "k" } }, chains: { g: ["A/x"] }, disabled: {} },
};
// 页面里真实的 S.cfg 一定是 applyCfg 产出的形态：provider 带 key_clear:false
function cleanCfg(chains) {
  return {
    providers: { A: { key: "", key_clear: false } },
    chains: { g: chains }, disabled: {}, listen_key: "",
  };
}

let failed = 0;
function check(label, cond, extra) {
  console.log((cond ? "ok   " : "FAIL ") + label + (extra ? "  " + extra : ""));
  if (!cond) failed++;
}

function make() {
  const queue = [];
  const fetchStub = function () {
    const r = queue.shift();
    return Promise.resolve({
      status: r.status,
      headers: { get: (k) => (k === "ETag" ? (r.etag || null) : null) },
      json: () => Promise.resolve(r.body),
    });
  };
  const S = { cfg: null, meta: null, errors: [{ msg: "old" }], dirty: false };
  let cleaned = 0;
  const cleanDirty = () => { cleaned++; S.dirty = false; };
  const run = new Function("S", "clone", "cleanDirty", "$", "fetch", harness)(
    S, (x) => JSON.parse(JSON.stringify(x)), cleanDirty, () => ({ style: {} }), fetchStub);
  run.S = S;
  run.cleaned = () => cleaned;
  run.peek = (r) => queue.push(r);
  run.next = () => queue.shift();
  return run;
}

(async function () {
  // 1. 轮询在途时用户动了手 → 整批作废，改动与保存条都保住
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/x"]);
    t.S.dirty = true;
    t.peek({ status: 200, etag: 'W/"1"', body: { ok: true, config: { providers: { A: { key: "k" } }, chains: { g: ["A/x", "A/new"] }, disabled: {} } } });
    const p = t.loadCfg(true);
    t.Store.gen++;                      // 请求在路上时用户拖了行/改了配置
    const changed = await p;
    check("在途动手 → 本轮作废", changed === false);
    check("在途动手 → 配置没被覆盖", t.S.cfg.chains.g.length === 1);
    check("在途动手 → 保存条还在", t.cleaned() === 0 && t.S.dirty === true);
  }

  // 2. 304 且内容没变 → 一个字都不写回页面
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/x"]);
    t.Store.cache.cfg = { etag: 'W/"1"', data: CFG };
    t.peek({ status: 304 });
    const changed = await t.loadCfg(true);
    check("304 无变化 → 视为未变", changed === false);
    check("304 无变化 → 不清保存条", t.cleaned() === 0);
  }

  // 3. 304 但请求发出后用户动了手 → 同样作废（旧代码这里会漏判代际）
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/x", "A/user"]);
    t.S.dirty = true;
    t.Store.cache.cfg = { etag: 'W/"1"', data: CFG };
    t.peek({ status: 304 });
    const p = t.loadCfg(true);
    t.Store.gen++;
    const changed = await p;
    check("304 在途动手 → 本轮作废", changed === false);
    check("304 在途动手 → 改动保留", t.S.cfg.chains.g.length === 2);
    check("304 在途动手 → 保存条保留", t.S.dirty === true && t.cleaned() === 0);
  }

  // 4. 用户主动读取（放弃改动/恢复备份）不带 guard → 照旧覆盖并清条
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/dirty"]);
    t.S.dirty = true;
    t.peek({ status: 200, etag: 'W/"2"', body: CFG });
    const changed = await t.loadCfg(false);
    check("主动读取 → 覆盖成功", changed === true && t.S.cfg.chains.g[0] === "A/x");
    check("主动读取 → 清保存条", t.cleaned() === 1);
  }

  // 5. 轮询在途 + 用户放弃改动：两条请求不能并成一条，guard 不能传染
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/dirty"]);
    t.peek({ status: 200, etag: 'W/"3"', body: CFG });
    const poll = t.loadCfg(true);
    t.peek({ status: 200, etag: 'W/"4"', body: CFG });
    const user = t.loadCfg(false);      // 若不从在途槽里分开，这里会拿到上面那条带 guard 的
    t.Store.gen++;                      // 轮询那份作废
    const [a, b] = await Promise.all([poll, user]);
    check("轮询那份作废", a === false);
    check("用户那份生效", b === true && t.S.cfg.chains.g[0] === "A/x");
  }

  // 6. 内容真变了且用户没动手 → 正常应用
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/x"]);
    t.peek({ status: 200, etag: 'W/"5"', body: { ok: true, config: { providers: { A: { key: "k" } }, chains: { g: ["A/x", "A/z"] }, disabled: {} } } });
    const changed = await t.loadCfg(true);
    check("真变化 → 已应用", changed === true && t.S.cfg.chains.g.length === 2);
    check("真变化 → 清保存条", t.cleaned() === 1);
  }

  // 7. 同 key 同语义的并发请求仍然合并成一次（ETag/带宽不能被拆散）
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/x"]);
    t.peek({ status: 200, etag: 'W/"6"', body: CFG });
    const p1 = t.loadCfg(true), p2 = t.loadCfg(true);
    check("同语义并发 → 共用在途（队列只有一个响应）", t.next() === undefined);
    check("同语义并发 → 结果一致", (await p1) === (await p2));
  }

  // 8. 内容与页面全等，但用户点了「放弃改动」→ 仍要清掉保存条
  //    （改一格又改回原值：S.dirty=true 但两边 JSON 全等，不 force 就永远留着保存条，
  //      busyNow 恒真，轮询永久让路）
  {
    const t = make();
    t.S.cfg = cleanCfg(["A/x"]);
    t.S.dirty = true;
    t.peek({ status: 200, etag: 'W/"7"', body: CFG });
    const changed = await t.loadCfg(false, true);
    check("放弃改动 → 内容全等也算生效", changed === true);
    check("放弃改动 → 保存条清掉", t.cleaned() === 1 && t.S.dirty === false);
  }

  console.log(failed ? "\n失败 " + failed + " 项" : "\n全部通过");
  process.exit(failed ? 1 : 0);
})();