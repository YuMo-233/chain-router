# -*- coding: utf-8 -*-
"""通道顺序判据（ThinkingFragmentMerger，1 帧前瞻）的通道断言。

第一部分只测通道先后，不碰网络、不读 config（PR #4 tests/测试_通道顺序.py 的断言
逐条搬到 ThinkingFragmentMerger 上）：
  · ('think', text)     思考通道来货（扣住的那帧并进思考，本帧照常）
  · ('text', text)      正文通道来货（见过思考则先扣一帧）
  · ('other', text)     工具调用 / 流结束：扣住的那帧定案成正文发出

第二部分是端到端（本地假上游 + 临时 config + --no-browser），两条都是
「同一段正文只出现一次」：
  N1 断流接手那趟不启用碎片归并（正文只落正文通道、每个标记恰好一次）
  N2 同流复述帧（thinking+content 同帧的回放）扣住后释放，只发一次
"""
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from router.thinking import ThinkingFragmentMerger

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  OK  %s" % name)
    else:
        FAIL += 1
        print("  FAIL %s  %s" % (name, detail))


def run(frames):
    """与 server.try_stream 的接线同构：thinking→并进思考，content→扣一帧，
    other（工具/结束）与流末→扣住的那帧当正文发。"""
    m = ThinkingFragmentMerger()
    out = []
    for ch, txt in frames:
        if ch == 'think':
            if m.pending:
                held = m.thinking()
                if held:
                    out.append(('think', held))
            m.see_thinking()
            if txt:
                out.append(('think', txt))
        elif ch == 'text':
            pieces, held = m.content(txt)
            if held:
                continue
            for p in pieces:
                out.append(('text', p))
        elif ch == 'other':
            if m.pending:
                held = m.take_body()
                if held:
                    out.append(('text', held))
            if txt:
                out.append(('other', txt))
    if m.pending:
        out.append(('text', m.take_body()))
    return out


def body_text(out):
    return "".join(t for c, t in out if c == 'text')


def think_text(out):
    return "".join(t for c, t in out if c == 'think')


# ── 1. T→B(2字)→T→B：夹心正文并入思考 ──
out = run([('think', '想啊想'), ('text', '嗯嗯'), ('think', '继续想'), ('text', '这是正式答案')])
check('1 夹心正文并入思考通道', think_text(out) == '想啊想嗯嗯继续想', repr(think_text(out)))
check('1 正文只剩正式答案', body_text(out) == '这是正式答案', repr(body_text(out)))
check('1 频道先 think 后 text', [c for c, _ in out] == ['think', 'think', 'think', 'text'],
      repr([c for c, _ in out]))

# ── 2. 正常 T→B：正文一字不少（末尾扣到流末 flush）──
out = run([('think', '想'), ('text', '你好世界，一字不少。')])
check('2 正文一字不少', body_text(out) == '你好世界，一字不少。', repr(body_text(out)))
check('2 思考不串进正文', think_text(out) == '想', repr(think_text(out)))

# ── 3. 硬边界：漏出的正文自己拆成两帧 —— 只扣第一段（一段前瞻的固有上限）──
out = run([('think', '想'), ('text', '碎'), ('text', '两帧'), ('think', '再想')])
check('3 硬边界不丢字', body_text(out) == '碎两帧', repr(body_text(out)))
check('3 两帧都算正文', [c for c, _ in out if c == 'text'] != [], repr(out))

# ── 4. 纯正文流（无思考）：绝不扣 ──
out = run([('text', '直接回答'), ('text', '第二段')])
check('4 纯正文不扣', body_text(out) == '直接回答第二段', repr(body_text(out)))
check('4 纯正文无思考通道', think_text(out) == '', repr(think_text(out)))

# ── 5. 思考后紧跟工具/结束：扣住的那帧定案成正文先发出，不丢 ──
out = run([('think', '想'), ('other', 'tool_or_finish')])
check('5 other 帧不被扣', [c for c, _ in out] == ['think', 'other'], repr(out))
out = run([('think', '想'), ('text', '扣住的正文'), ('other', 'tool_or_finish')])
check('5 工具/结束前释放扣住正文', body_text(out) == '扣住的正文', repr(out))
check('5 释放后 other 帧仍在', [c for c, _ in out] == ['think', 'text', 'other'], repr(out))

# ── 6. 空思考后跟正文（没进过思考通道）不误扣 ──
g = ThinkingFragmentMerger()
pieces, held = g.content('开头')
check('6 首帧正文直接放行', pieces == ['开头'] and held is False, repr((pieces, held)))

# ── 7. 确定性：同样输入两次结果逐字节相同 ──
o1 = run([('think', 'a'), ('text', 'b'), ('think', 'c'), ('text', 'd')])
o2 = run([('think', 'a'), ('text', 'b'), ('think', 'c'), ('text', 'd')])
check('7 确定性一致', o1 == o2, repr((o1, o2)))

# ── 8. 只扣一段：hold 一次后紧接 text 立即放行 ──
g = ThinkingFragmentMerger()
g.see_thinking()
y = g.content('p')
z = g.content('q')
check('8 第一段正文被扣', y == ([], True), repr(y))
check('8 第二段正文释放第一段', z == (['p', 'q'], False), repr(z))

# ── 9. 每字符只落一个通道，不双发 ──
for frames in ([('think', 'T1'), ('text', 'B1'), ('think', 'T2'), ('text', 'B2')],
               [('think', 'T1'), ('text', 'B1'), ('text', 'B2')],
               [('think', 'T1'), ('text', 'B1'), ('other', 'fin')]):
    out = run(frames)
    src = body_text(out) + think_text(out)
    total = sum(len(t) for _, t in frames if t and _ != 'other')
    check('9 每字符只出现一次 %r' % (frames,), len(src) == total, repr(src))

# ================= 端到端：同一段正文只出现一次 =================
DONE = '[DONE]'


def frame(content=None, *, finish=None, **delta):
    if content is not None:
        delta['content'] = content
    return {'id': 'c', 'object': 'chat.completion.chunk',
            'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}


class Fake(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        m = body['model']
        self.server.calls.setdefault(m, []).append(body)
        sc = self.server.scripts[m]
        ev = sc[min(len(self.server.calls[m]), len(sc)) - 1]
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for e in ev:
            d = DONE if e == DONE else json.dumps(e, ensure_ascii=False)
            self.wfile.write(('data: ' + d + '\n\n').encode())
            self.wfile.flush()
        # 不补 finish / DONE：脚本在任意一帧结束后网关就读到 EOF（断流）


class E2E:
    def __init__(self):
        self.up = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        self.up.scripts, self.up.calls = {}, {}
        threading.Thread(target=self.up.serve_forever, daemon=True).start()
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / 'router', self.tmp / 'router',
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy(ROOT / 'chain_router.py', self.tmp)
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            self.port = s.getsockname()[1]
        self.members = ['m1', 'm2', 'm3', 'm4']
        cfg = {'listen_port': self.port, 'listen_key': 't', 'chain_timeout': 20,
               'silent_timeout': 8, 'inline_retry': 0, 'inline_retry_wait': 0,
               'session_affinity': False, 'hold_tool_calls': True,
               'continue_on_truncate': True, 'fail_threshold': 99,
               'silent_timeout_cooldown': 0, 'cooldown_seconds': 0,
               'providers': {'fake': {'base': 'http://127.0.0.1:%d/v1' % self.up.server_port,
                                      'key': 'k'}},
               'chains': {'c_' + m: ['fake/' + m] for m in self.members}}
        (self.tmp / 'config.json').write_text(json.dumps(cfg), encoding='utf-8')
        self.proc = subprocess.Popen([sys.executable, '-X', 'utf8', 'chain_router.py', '--no-browser'],
                                     cwd=str(self.tmp), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for _ in range(120):
            try:
                urllib.request.urlopen('http://127.0.0.1:%d/healthz' % self.port, timeout=1)
                break
            except OSError:
                time.sleep(.1)

    def close(self):
        try:
            self.proc.terminate()
        except Exception:
            pass
        try:
            self.up.shutdown()
        except Exception:
            pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run(self, member, scripts):
        self.up.scripts.clear()
        self.up.calls.clear()
        self.up.scripts[member] = scripts
        out = []
        body = {'model': 'c_' + member, 'stream': True, 'max_tokens': 100,
                'messages': [{'role': 'user', 'content': 'hi'}]}
        req = urllib.request.Request('http://127.0.0.1:%d/v1/chat/completions' % self.port,
                                     data=json.dumps(body).encode(),
                                     headers={'Authorization': 'Bearer t',
                                              'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            for raw in r:
                s0 = raw.strip()
                if not s0.startswith(b'data:'):
                    continue
                p = s0[5:].strip()
                if p == b'[DONE]':
                    continue
                try:
                    o = json.loads(p)
                except Exception:
                    continue
                if o.get('error'):
                    out.append(('E', str(o['error'])[:40]))
                    continue
                dl = ((o.get('choices') or [{}])[0] or {}).get('delta') or {}
                if dl.get('reasoning_content'):
                    out.append(('T', dl['reasoning_content']))
                if dl.get('content'):
                    out.append(('B', dl['content']))
        return out


E = E2E()
try:
    # ── N1 断流接手：接手那趟不启用碎片归并 ──
    # 第一趟发满 400 字正文后断流；接手那趟先回放这 400 字（被裁掉，回放够了
    # 才放开扣住的开头），随后新正文 d 落地；再回到思考 T_Y，接着来一段正文 e、
    # 又回到思考 T_Z。碎片归并在接手路径误启用时，e 会被扣住并并进思考通道，
    # 正文通道里没有它（d 之后的正文都不对劲）。
    b = 'b' * 400
    d = 'd' * 20
    e = 'e' * 20
    g = 'g' * 20
    T_A = frame(reasoning_content='A' * 20)
    T_X = frame(reasoning_content='X' * 20)
    T_Y = frame(reasoning_content='Y' * 20)
    T_Z = frame(reasoning_content='Z' * 20)
    FIN = frame(finish='stop')
    out = E.run('m1', [[T_A, frame(b)],
                       [T_X, frame(b[:300]), frame(b[300:]), frame(d), T_Y, frame(e),
                        T_Z, frame(g), FIN, DONE]])
    bt = ''.join(t for k, t in out if k == 'B')
    tt = ''.join(t for k, t in out if k == 'T')
    check('N1 接手后每个正文字符只出现一次',
          [bt.count(ch) for ch in 'bdeg'] == [400, 20, 20, 20],
          [bt.count(ch) for ch in 'bdeg'])
    check('N1 接手那趟的正文不并进思考通道',
          tt.count('b') == 0 and tt.count('d') == 0 and tt.count('e') == 0
          and tt.count('g') == 0, repr(tt[-60:]))
    check('N1 接手确实发生了（同一成员被调两趟）',
          len(E.up.calls.get('m1', [])) == 2,
          {k: len(v) for k, v in E.up.calls.items()})

    # ── N2 碎片释放后的同流复述去重仍然生效 ──
    # 正文 p、q 两帧发完（第一帧被碎片归并扣过、随后释放）→ 回到思考（replay 记下这段
    # 复述窗口）→ 上游原地复述 p、q → 两帧都得被 replay 丢掉，只剩新正文 r。
    # 释放时若把这段再记一次账（replay.feed 默认 record=True），复述窗口会变成
    # p+q+p，复述就丢不掉了。
    out = E.run('m2', [[T_A, frame('p' * 20), frame('q' * 20), T_Y,
                        frame('p' * 20), frame('q' * 20), frame('r' * 20), FIN, DONE]])
    bt = ''.join(t for k, t in out if k == 'B')
    check('N2 释放后同流复述仍被丢掉',
          [bt.count(ch) for ch in 'pqr'] == [20, 20, 20],
          [bt.count(ch) for ch in 'pqr'])
finally:
    E.close()

print("")
print("%d 通过 / %d 失败" % (PASS, FAIL))
sys.exit(0 if FAIL == 0 else 1)