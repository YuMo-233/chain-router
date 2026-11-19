"""speed：测速（整轮耗时 ÷ 输出 token）、speed.json 读写。"""
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import socket
import tempfile
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unicodedata import east_asian_width

from .state import *
from .core import *
# 测速要按思考/正文分开统计「谁快谁慢」，拆分口径必须和出口一致，
# 所以直接用 thinking 模块的那份实现，不在这里重写一遍。
from .thinking import thinking_text

# ------------------------------------------------------------ 测速

# 「这个模型大概多快」＝ 整轮总耗时 ÷ 输出 token 数。
# 总耗时从"请求发出去"算到"最后一个字到"，所以等首字的时间也算在里面——
# 按用户的原话，这就是"这一轮的平均 token 速度"。
# 测速的全局态（SPEED/SPEED_LOCK/SPEED_GATE/SPEED_BUSY 等）在 state.py：
# speed.json 是测量值不是配置， Handler（run_speed）也要改 SPEED_BUSY，
# 所以统一放全局态单点，speed.py 从那里 import。


def speed_max_tokens(cfg):
    """测速请求最多让它吐多少 token。小是刻意的：测速不该比正经请求还贵。"""
    try:
        n = int((cfg or {}).get("speed_max_tokens") or 32)
    except Exception:
        n = 32
    n = max(8, min(n, 512))
    # 思考型模型可能把这一点额度全烧在思考上。开了"思考余量"就抬高到
    # 至少 128，给它留出正文空间——成本还是零头，但量出来的更接近全貌。
    if (cfg or {}).get("speed_think_headroom"):
        n = max(n, 128)
    return n


def speed_path():
    return os.path.join(os.path.dirname(os.path.abspath(CONFIG_PATH)), "speed.json")


def load_speed():
    try:
        with open(speed_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        set_speed({})
        if isinstance(d, dict):
            for k, v in d.items():
                if not isinstance(v, dict):
                    continue
                if v.get("err"):
                    continue          # 失败记录不该落盘，读到了也丢
                # 字段类型校验：手改过的 speed.json 若把 tps 写成字符串，
                # 前端排序会静默变成 NaN。坏一条别拖垮整张表。
                # 自动测速条目可能只有 auto 没有手动 tps——那不是坏数据，留着
                tps = v.get("tps")
                has_auto = isinstance(v.get("auto"), dict) and (v["auto"].get("samples"))
                if not has_auto and (not isinstance(tps, (int, float)) or tps <= 0):
                    continue
                SPEED[k] = v
    except Exception as e:
        set_speed({})
        log("speed.json 读不出来（%s），测速记录已清空，重新测一遍就好" % e)


def migrate_speed_keys():
    """停机期间改过供应商名的话，speed.json 里的键就对不上了：读数会按
    「不在 live 名单」被静默清零。按「模型名相同、前缀不同、恰好一对一」
    把读数搬过去（和 migrate_member_keys 一个约定），搬不了的才丢弃。"""
    live = {m for ms in ((CONFIG or {}).get("chains") or {}).values() for m in ms}
    stale = [m for m in list(SPEED.keys()) if m not in live]
    moved = []
    for old in stale:
        if "/" not in old:
            SPEED.pop(old, None)
            continue
        model = old.split("/", 1)[1]
        cands = [m for m in live if m.split("/", 1)[-1] == model and m not in SPEED]
        if len(cands) == 1:
            SPEED[cands[0]] = SPEED[old]
            moved.append("%s → %s" % (old, cands[0]))
        SPEED.pop(old, None)
    if moved:
        log("测速记录跟着改名搬了：%s" % "；".join(moved))
        save_speed()


def save_speed():
    """原子写：写一半断电也不会留下半截 JSON，把下次启动的读数搞没。
    顺手清掉两类不该留在文件里的条目：已删除成员的幽灵读数、失败记录。"""
    with SPEED_LOCK:
        # 只过滤"写进文件的内容"，别动内存里的 SPEED：
        # 失败记录要留在内存给页面显示"测速失败"，只是不落盘
        live = {m for ms in ((CONFIG or {}).get("chains") or {}).values() for m in ms}
        on_disk = {m: v for m, v in SPEED.items()
                   if m in live and isinstance(v, dict) and not v.get("err")}
        data = json.dumps(on_disk, ensure_ascii=False, indent=2) + "\n"
        path = speed_path()
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(prefix=".speed-", suffix=".tmp",
                                       dir=os.path.dirname(path) or ".")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            json.loads(data)
            os.replace(tmp, path)
            tmp = None
        except Exception as e:
            log("测速结果没存下来（不影响使用）：%s" % e)
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass


def speed_snapshot(cfg=None):
    """只下发还活着的成员，删掉的成员不会在页面上留下幽灵读数。"""
    cfg = cfg if cfg is not None else CONFIG
    live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
    with SPEED_LOCK:
        return {m: dict(v) for m, v in SPEED.items() if m in live}


_AUTO_LAST_SAVE = [0.0]   # 上次自动采样落盘时刻，节流用（模块级 list 免得 global）


def record_auto_sample(member, tok, ms, est):
    """真实请求成功后采一个样本（token 数 + 整轮耗时），滑动窗口最近 N 次。
    不满 AUTO_SPEED_N 次不出读数——短请求 tps 虚高，10 次平均才稳。
    tok 优先上游 usage（est=False），没有就 est_tokens 估的（est=True）。
    返回 True 表示本次让该成员「首次凑满 N 次、读数刚出现」——调用方据此强制落盘。
    """
    if not member or tok <= 0:
        return False
    # 缓存命中/本地假上游可能整轮 <1ms，取整后是 0——别因为 0ms 把样本丢了，
    # 钳到 1ms。真实上游几十上百 ms，这点误差可忽略。
    ms = max(1, int(ms))
    n = AUTO_SPEED_N
    with SPEED_LOCK:
        row = SPEED.get(member)
        if not isinstance(row, dict):
            row = {}
            SPEED[member] = row
        auto = row.get("auto")
        if not isinstance(auto, dict):
            auto = {}
            row["auto"] = auto
        samples = auto.get("samples")
        if not isinstance(samples, list):
            samples = []
            auto["samples"] = samples
        had_tps = "tps" in auto
        samples.append([int(tok), int(ms), bool(est)])
        if len(samples) > n:
            del samples[:-n]          # 滑动：只留最近 N 次
        auto["at"] = int(time.time())
        if len(samples) < n:
            auto.pop("tps", None)     # 没凑够：明确无读数，页面不显示
            return False
        total_tok = sum(s[0] for s in samples)
        total_ms = sum(s[1] for s in samples)
        # 公式与手动测速同口径：总 token ÷ 总耗时（含首字等待），不取逐次平均
        auto["tps"] = round(total_tok / (total_ms / 1000.0), 1) if total_ms > 0 else 0
        auto["n"] = len(samples)
        auto["est"] = any(s[2] for s in samples)   # 只要有估的就标估
        return not had_tps


def flush_auto_speed(force=False):
    """自动采样节流写盘：首次凑满 N 次（force）立刻写，其余每 2 秒最多写一次。
    高频路由下不能每个请求都 dump JSON，2 秒节流够守住「重启保留」又不伤性能。
    """
    now = time.time()
    if not force and now - _AUTO_LAST_SAVE[0] < 2.0:
        return
    _AUTO_LAST_SAVE[0] = now
    try:
        save_speed()
    except Exception:
        pass


def est_tokens(text):
    """上游没给 usage 时的粗估：汉字约 1 token/字，拉丁字母约 4 字符/token。
    只用来比较快慢，不追求精确，页面上会标「估」。"""
    cjk = other = 0
    for ch in text:
        if ord(ch) > 0x2E7F:
            cjk += 1
        elif ch.strip():
            other += 1
    return max(1, int(math.ceil(cjk + other / 4.0)))


class MeasureAbort(RuntimeError):
    """测速被时间封顶掐断/读不完：这是「慢」，不是「坏」。
    绝不能计入健康失败——不然连测几次，一个只是慢的成员就被冷却了。
    也不该触发非流式重试：再发一次照样超时，纯白等白花钱。"""


def probe_once(member, cfg, stream):
    """
    真发一次小请求，量耗时和 token。返回 {tps,ms,tok,ttft,est,rtok,rtok_est}。

    思考型模型（o1 / R1 / 开思考的 claude）会先吐一大段 reasoning 再出正文：
    - usage 里的 completion_tokens 本来就含思考，分子分母都是真账；
    - usage 里若带 reasoning_tokens 明细（OpenAI o 系列），原样带回去给页面显示；
    - 没 usage 只能估算时，把 delta 里的思考文本也收进来一起数字符，
      否则"思考 20 秒吐 5 个字"会被算成超快，严重失真。
    """
    mt = speed_max_tokens(cfg)
    body = {"model": member,
            "messages": [{"role": "user", "content": SPEED_PROMPT}],
            "max_tokens": mt, "temperature": 0}
    # 总时限：正常模型几秒就完；思考型模型想了 90 秒还没完就掐，
    # 不然一次测速可能挂好几分钟，还把费用拖到不可控
    cap = int(min(float(cfg.get("request_timeout") or 180), SPEED_TOTAL_CAP))
    deadline = time.time() + cap
    cut = False
    cut_why = ""
    if stream:
        body["stream"] = True
        # 让上游在最后一帧带上 usage，这样 token 数是"真的"而不是估的。
        # 不支持这个字段的上游会报 400，外层会退回非流式再试一次。
        body["stream_options"] = {"include_usage": True}
    t0 = time.time()
    tok = 0
    rtok = 0            # usage 里明确报的思考 token 数（o 系列有，别的家不一定）
    ttft = 0.0
    text = []
    think = []          # 流里收到的思考文本（没 usage 时靠它估算）
    resp = upstream(member, body, stream, cfg=cfg)
    try:
        if stream:
            while True:
                left = deadline - time.time()
                if left <= 0:
                    cut = True
                    cut_why = "思考/生成超过 %d 秒被掐断，这个数只是前一段的吞吐" % cap
                    break
                # readline 本身也能把人挂住：每次都把 socket 超时收紧到
                # 「剩余总时限」以内，到点必断，不会偷偷多挂一个 silent_timeout
                read_timeout(resp, min(left, float(cfg.get("silent_timeout") or 45)))
                try:
                    line = resp.readline()
                except (TimeoutError, socket.timeout):
                    # 上游半路没声了：手里这半截也量完了。必须标记成 cut——
                    # 以前不带标记，半截样本冒充正常读数参与排序
                    cut = True
                    cut_why = "上游中途没声了（超时），这个数只是已收到部分的吞吐"
                    break
                if not line:
                    break
                if not line.startswith(b"data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == b"[DONE]":
                    break
                try:
                    obj = json.loads(chunk)
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("error"):
                    err = obj["error"]
                    raise RuntimeError(str(err.get("message") if isinstance(err, dict)
                                           else err)[:500])
                u = obj.get("usage")
                if isinstance(u, dict):
                    try:
                        n = int(u.get("completion_tokens") or 0)
                        if n > 0:
                            tok = n
                    except Exception:
                        pass
                    det = u.get("completion_tokens_details")
                    if isinstance(det, dict):
                        try:
                            r = int(det.get("reasoning_tokens") or 0)
                            if r > 0:
                                rtok = r
                        except Exception:
                            pass
                d = ((obj.get("choices") or [{}])[0] or {}).get("delta") or {}
                piece = d.get("content")
                if isinstance(piece, str) and piece:
                    if not ttft:
                        ttft = time.time() - t0
                    text.append(piece)
                th = thinking_text(d)
                if th:
                    think.append(th)
        else:
            # 非流式之前完全没管总时限：思考型模型可以从 90 秒一路想到天荒地老。
            # 读超时压到剩余时限以内，到点还没读完就明说「量不出」，不冒充完整测量
            left = deadline - time.time()
            if left <= 0:
                raise MeasureAbort("思考/生成超过 %d 秒被掐断，量不出速度" % cap)
            read_timeout(resp, min(left, float(cfg.get("plain_first_timeout") or 90)))
            try:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
            except (TimeoutError, socket.timeout):
                raise MeasureAbort("思考/生成超过 %d 秒没读完，被掐断，量不出速度" % cap)
            # 非流式能读完整就说明上游已经生成完毕：tok 是完整 usage，这是有效读数，
            # 别再标 cut 说"只是前一段的吞吐"（以前文案与事实不符）
            u = data.get("usage") if isinstance(data, dict) else None
            if isinstance(u, dict):
                try:
                    tok = int(u.get("completion_tokens") or 0)
                except Exception:
                    tok = 0
            msg0 = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
            content = msg0.get("content") or ""
            if isinstance(content, str) and content:
                text.append(content)
            th = thinking_text(msg0 if isinstance(msg0, dict) else {})
            if th:
                think.append(th)
    finally:
        try:
            resp.close()
        except Exception:
            pass

    elapsed = max(0.001, time.time() - t0)
    est = False
    rtok_est = 0
    if tok <= 0:
        if not text and not think:
            raise MeasureAbort("一个字都没返回，量不出速度")
        # 估算要连思考一起算：只数正文的话，思考 20 秒吐 5 个字
        # 会被算成"超快"，排序时就全是假象
        tok = est_tokens("".join(text) + "".join(think))
        est = True
        if think:
            rtok_est = est_tokens("".join(think))
    # 样本太小（只回了三五个 token，或者 1ms 就结束）算出来的速度没有意义，
    # 标一下让页面别把它当成正经读数——宁可写"这个不准"，也别给个 2000 tok/s 骗人。
    weak = bool(tok < 8 or elapsed < 0.12)
    out = {"tps": round(tok / elapsed, 1), "ms": int(elapsed * 1000), "tok": tok,
           "ttft": int(ttft * 1000), "est": est, "weak": weak}
    if not text and think:
        out["think_only"] = True      # 只吐了思考没吐正文：量的是思考速度，页面要说明
    if cut:
        # 掐断过的读数只代表"那一段"的吞吐，悬停里要说明，别冒充完整测量
        out["cut"] = True
        out["reason"] = cut_why or ("思考/生成超过 %d 秒被掐断，这个数只是前一段的吞吐" % cap)
    if rtok:
        out["rtok"] = rtok                 # usage 明报的思考 token 数
    elif rtok_est:
        out["rtok_est"] = rtok_est         # 估出来的思考 token 数
    return out


def measure_member(member, cfg):
    """先流式（能顺便量首字），不行再退回非流式。"""
    try:
        r = probe_once(member, cfg, True)
        r["mode"] = "流式"
        return r
    except Exception as e1:
        if isinstance(e1, MeasureAbort):
            # 慢，不是坏：不进非流式白等（再发照样超时），也别让外层记健康失败
            return {"err": explain(e1), "kind": "measure", "cut": True}
        kind, _ = classify_exc(e1)
        # 超时/鉴权/额度/模型不存在：再发一次只是白等白花钱。
        # 但 request（400）要重试——最常见的原因是上游不认识 stream_options，
        # 换成非流式往往就通了，这也是保留非流式这条路的原因。
        if kind in ("transient", "auth", "quota", "missing"):
            return {"err": explain(e1), "kind": kind}
        try:
            r = probe_once(member, cfg, False)
            r["mode"] = "非流式"
            return r
        except Exception as e2:
            # 把错误类型带回去：429 要按额度冷却，不能一律当成"其它"
            k2, _ = classify_exc(e2)
            return {"err": explain(e2), "kind": k2}

