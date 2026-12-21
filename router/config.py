"""config：配置域——全局默认、normalize、热重载、读写盘、备份轮转、
设置页 API（public_config / config_from_ui）、思考处理模式。"""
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
from . import state
from .core import *
from .core import _fold
from .health import *
# public_config 只用这一个测速小工具，整包 import 会绕圈，点名导入。
from .speed import speed_max_tokens
# 注入文案的上限和默认文案归 thinking 域管，这里点名引一下做校验。
from .thinking import INJECT_MAX, INJECT_DEFAULT_TEXT
from . import members      # 热重载后成员改名：快照的键也要跟着搬

# 首次启动没有 config.json 时，照着这份生成一份能打开的示例。
# 内容刻意保持中性：任意 OpenAI 兼容上游都能套，别把某家的真实地址写死进来。
DEMO_CONFIG = {
    "listen_port": 18800,
    "listen_key": "sk-my-router",
    "providers": {
        "provider-a": {"base": "https://api.example-a.com/v1", "key": "", "label": "上游 A"},
        "provider-b": {"base": "https://api.example-b.com/v1", "key": "", "label": "上游 B"},
        "local":      {"base": "http://127.0.0.1:8000/v1", "key": "", "label": "本机服务"}
    },

    "chains": {
        "demo": [
            "provider-a/model-x",
            "provider-b/model-y"
        ]
    },

    "aliases": {
        "gpt-4o": "demo",
        "claude-3-5-sonnet": "demo"
    },
    "default_chain": "demo",

    "silent_timeout": 45,
    "plain_first_timeout": 90,
    "request_timeout": 360,
    "chain_timeout": 0,
    "max_concurrency": 64,
    "fail_threshold": 2,
    "speed_max_tokens": 512,
    "open_browser": True
}


# ------------------------------------------------------------ 配置热重载

# 改完 config.json 不用重启：每次请求进来先看一眼文件改没改。
# 一重启代价很大——所有"哪个模型坏了、还要等多久"的记录会清零，等于重新踩坑。
CONFIG_MTIME = 0.0
CONFIG_BAD_MTIME = 0.0     # 上次报过语法错的版本，同一个版本不重复刷屏
CONFIG_LOCK = threading.Lock()


def reload_config(force=False):
    """文件变了就换掉 CONFIG（保留健康记录）。返回 True 表示这次真的重载了。

    force：设置页刚写完文件，就算 mtime 撞在同一秒（有些文件系统精度只到秒）
    也要重读，否则页面显示"已保存"，服务却还在用旧配置。
    """
    global CONFIG_MTIME, CONFIG_BAD_MTIME, CONFIG_GONE_WARNED
    try:
        mtime = os.path.getmtime(CONFIG_PATH)
        CONFIG_GONE_WARNED = False
    except FileNotFoundError:
        # 文件被删了：服务继续用旧配置没问题，但一声不吭会让人
        # 以为改配置没生效，排查半天才发现文件早没了。只提醒一次。
        if not CONFIG_GONE_WARNED:
            CONFIG_GONE_WARNED = True
            log("config.json 不见了（被删了或改名了）。继续用内存里的旧配置，"
                "把文件放回来就会自动重新加载")
        return False
    except OSError:
        return False
    if not force and mtime == CONFIG_MTIME:
        return False
    with CONFIG_LOCK:
        if not force and mtime == CONFIG_MTIME:
            return False
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                new = json.load(f)
        except FileNotFoundError:
            return False
        except json.JSONDecodeError as e:
            if mtime != CONFIG_BAD_MTIME:
                CONFIG_BAD_MTIME = mtime
                line = ""
                try:
                    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                        line = (f.readlines()[e.lineno - 1] or "").strip()
                except Exception:
                    pass
                log("config.json 第 %d 行附近有问题：%s" % (e.lineno, e.msg))
                log("   这一行是：%s" % line)
                log("   常见原因：结尾多了/少了逗号、引号没配对、括号没闭合。现在继续用旧配置。")
            return False
        except Exception as e:
            # 跟 JSON 语法错一样按 mtime 去重：同一个坏文件不该每个请求刷一行
            if mtime != CONFIG_BAD_MTIME:
                CONFIG_BAD_MTIME = mtime
                log("config.json 读不了：%s（继续用旧配置）" % e)
            return False
        old_providers = dict(CONFIG.get("providers") or {})
        old_port = CONFIG.get("listen_port")
        old_conc = CONFIG.get("max_concurrency")
        old_cfg = dict(CONFIG)          # 手改配置改名时，快照的键也要跟着搬
        new, bad = normalize(new)
        for b in bad:
            log("config.json 有问题：%s" % b)
        if not (new.get("chains") or {}) and (CONFIG.get("chains") or {}):
            log("新配置里一个路由组都没有（改坏了吧？），先继续用旧的")
            # 记住"这个版本已经看过并拒绝了"：不然 mtime 一直不更新，
            # 之后每个请求都会重新解析、重新打这行日志。
            CONFIG_MTIME = mtime
            return False
        set_config(new)
        members.migrate_member_snap_keys(old_cfg, new)
        CONFIG_MTIME = mtime
        CONFIG_BAD_MTIME = 0.0
        log("配置已重新加载：%d 个组（%s）"
            % (len(new.get("chains") or {}), "、".join(new.get("chains") or {}) or "空"))
        # 已经删掉的成员，把它的健康记录也清掉，免得状态页上一直挂着幽灵条目
        gone = set(HEALTH.snapshot()) - {m for ms in (new.get("chains") or {}).values() for m in ms}
        if gone:
            with HEALTH.lock:
                for m in gone:
                    HEALTH.state.pop(m, None)
        # 供应商的地址/密钥改过了：之前那些失败记录已经不算数了（换 key 本来
        # 就是为了救回来）。不清的话，人刚改完还得对着「冷却 40 分钟」干等。
        # dirty 按 pid 算（成员串前缀是 pid）：名字变了/新家/删家都算，还有
        # base、key 动过的。名字没动但换了地址，冷却一样得清。
        new_providers = new.get("providers") or {}

        def pget(p, k):
            v = old_providers.get(p)
            return v.get(k) if isinstance(v, dict) else None

        old_pid_of = {c.get("pid"): n for n, c in old_providers.items()
                      if isinstance(c, dict) and c.get("pid")}
        dirty_pids = set()
        for name, c in new_providers.items():
            pid = c.get("pid")
            oldc = old_providers.get(old_pid_of.get(pid)) if pid in old_pid_of else None
            oldc = oldc if isinstance(oldc, dict) else {}
            if pid not in old_pid_of or oldc.get("base") != c.get("base") \
                    or oldc.get("key") != c.get("key"):
                dirty_pids.add(pid)
        for pid in set(old_pid_of) - {c.get("pid") for c in new_providers.values()
                                      if isinstance(c, dict)}:
            dirty_pids.add(pid)          # 删掉的供应商：故障记录也该清
        if dirty_pids:
            with HEALTH.lock:
                for m in list(HEALTH.state):
                    if m.split("/", 1)[0] in dirty_pids:
                        HEALTH.state.pop(m, None)
            pid_name_now = name_map(new)
            log("供应商设置改过了，它们的旧故障记录已清空：%s"
                % "、".join(sorted(pid_name_now.get(p, p) for p in dirty_pids)))
        # 置顶的成员被删了/改了名：那条置顶就没意义了，留着只会在概览上
        # 挂一条"组「x」临时置顶 y"的假消息。
        with PINS_LOCK:
            for g in list(PINS):
                ms = (new.get("chains") or {}).get(g) or []
                m = PINS[g]["member"]
                # 成员被删掉、或者被停用了，这条置顶就永远匹配不上：
                # 留着只会在概览上挂一条"生效中"的假消息。
                if m not in ms or m in disabled_of(new, g):
                    PINS.pop(g, None)
        RUNTIME_STATE_DIRTY.set()      # 清了旧故障/旧置顶，让落盘文件同步更新

        # 这两项是启动时定死的，改了也没用。不说清楚，人会以为已经生效了。
        if old_port and str(new.get("listen_port")) != str(old_port):
            log("注意：listen_port 改了要重启才生效（现在是 %s）" % old_port)
        if old_conc and str(new.get("max_concurrency")) != str(old_conc):
            log("注意：max_concurrency 改了要重启才生效（现在是 %s）" % old_conc)
        return True


# 五个超时项的默认值（normalize 坏值兜底 + 文档口径统一）。DEMO_CONFIG 里
# 不一定全有，所以单独列一份，别靠 .get 兜出 None 来。
TIMEOUT_DEFAULTS = {"silent_timeout": 45, "plain_first_timeout": 90,
                    "request_timeout": 360, "chain_timeout": 0,
                    "queue_timeout": 30}


def normalize(cfg):
    """
    把「能读成 JSON 但根本没法用」的写法挑出来。
    最常见的两种翻车：
      "chains": {"a": "prov/xxx"}   —— 字符串会被当成"一个字一个成员"去遍历
      "max_concurrency": 0          —— Semaphore(0) 之后所有请求永远排不上
    返回 (cfg, 问题列表)。能自动纠正的就地纠正，纠不了的报出来。
    """
    bad = []
    if not isinstance(cfg, dict):
        return {}, ["config.json 最外层要是一个 { ... } 对象"]

    # 这三个旋钮已被「组内等位」取代：老配置里残留的键直接清掉，
    # 否则配置文件里永远挂着两个不生效的数，看着像还在管用
    for _gone in ("retry_rounds", "retry_wait", "retry_wait_mode"):
        cfg.pop(_gone, None)

    raw_port = cfg.get("listen_port")
    if raw_port is None:
        cfg["listen_port"] = 18800
    else:
        try:
            port = int(raw_port)
            if not (1 <= port <= 65535):
                raise ValueError
            cfg["listen_port"] = port
        except Exception:
            bad.append("listen_port 要写 1~65535 的整数，现在写的是 %r（先按 18800 跑）"
                       % (raw_port,))
            cfg["listen_port"] = 18800

    raw_conc = cfg.get("max_concurrency")
    if raw_conc is None:
        cfg["max_concurrency"] = 64
    else:
        try:
            conc = int(raw_conc)
            if conc < 1:
                raise ValueError
            cfg["max_concurrency"] = conc
        except Exception:
            # 写成 0 或负数时 Semaphore 会直接抛异常，服务根本起不来。
            # 这里兜个 64 把它救起来，但一定要说，不然人会以为自己设的是别的值。
            bad.append("max_concurrency 要写正整数（默认 64），现在写的是 %r（先按 64 跑）"
                       % (raw_conc,))
            cfg["max_concurrency"] = 64

    for k in ("silent_timeout", "plain_first_timeout", "request_timeout",
              "chain_timeout", "queue_timeout"):
        if k in cfg:
            try:
                v = float(cfg[k])
                # chain_timeout 允许 0：0 = 整组不限。别的超时填 0 等于"每个请求必超时"，
                # 是手滑，必须拦住；但整组总时限填 0 是有意义的选择（慢模型排在后面
                # 时不会被前面的人把时间吃光），兜底交给 chain_fuse。
                if v < 0 or (v <= 0 and k != "chain_timeout"):
                    raise ValueError
                # 45 就写 45，不要写成 45.0——人打开 config.json 看到小数会愣一下
                cfg[k] = int(v) if v.is_integer() else v
            except Exception:
                # 坏值不能原样留着生效：请求路径 float(CONFIG[k]) 会每发必崩
                #（server 的排队等待、测速的静默超时都直接 float）。
                # 像端口/并发一样回填默认值，报一条让人知道写的不是这个数。
                d = TIMEOUT_DEFAULTS.get(k, 45)
                bad.append("%s 要写正数（秒），现在写的是 %r（先按 %s 跑）"
                           % (k, cfg[k], d))
                cfg[k] = d

    provs = cfg.get("providers")
    if provs is None:
        cfg["providers"] = {}
    elif not isinstance(provs, dict):
        bad.append("providers 要写成 {名字: {...}} 的对象")
        cfg["providers"] = {}
    else:
        # 先给每家配齐/核对 pid（身份证号）。重复的重新发号，缺的补发——
        # pid 是内部稳定标识，改名跟它无关，所以名字怎么改 pid 都不动。
        taken = set()
        for name, c in provs.items():
            if isinstance(c, dict) and PID_RE.match(str(c.get("pid") or "")):
                taken.add(c["pid"])
        for name, c in list(provs.items()):
            if not isinstance(c, dict):
                bad.append("providers.%s 要写成 {...} 对象（里面放 base 和 key），"
                           "现在写成了 %s" % (name, type(c).__name__))
                provs.pop(name, None)
                continue
            if not str(c.get("base") or "").strip():
                bad.append("providers.%s 少了 base（供应商地址）" % name)
            pid = str(c.get("pid") or "")
            if PID_RE.match(pid):
                if pid in taken and any(c2.get("pid") == pid and c2 is not c
                                        for n2, c2 in provs.items()
                                        if isinstance(c2, dict)):
                    # 同一个 pid 挂在两家身上：重新发号，别让成员串认错人
                    newp = new_pid(taken)
                    c["pid"] = newp
                    taken.add(newp)
                    log("providers.%s 的 pid %s 和别家重复了，已重新发号 %s"
                        % (name, pid, newp))
            else:
                c["pid"] = new_pid(taken)
                taken.add(c["pid"])

    nm_pid = pid_map(cfg)

    chains = cfg.get("chains")
    if chains is None:
        cfg["chains"] = {}
    elif not isinstance(chains, dict):
        bad.append("chains 要写成 {组名: [成员, 成员]} 的对象")
        cfg["chains"] = {}
    else:
        for cname, ms in list(chains.items()):
            prob = name_problem(cname, "组名")
            if prob:
                bad.append(prob + "（这一组仍会加载，但建议改个名字）")
            if cname.startswith(SUB_REF_MARK):
                bad.append("组名「%s」不能以 @ 开头（@ 前缀留给子组引用，这一组仍会加载）" % cname)
            if not isinstance(ms, list):
                bad.append("chains.%s 要写成数组 [...]，现在写成了 %s。"
                           "补上左右方括号就行" % (cname, type(ms).__name__))
                chains.pop(cname, None)
                continue
            for m in list(ms):
                if isinstance(m, str) and is_sub_ref(m):
                    # 子组引用 @组名：这里只管格式；指向的组存不存在、引用有没有成环，
                    # 等所有组都建完统一查（见下面的子组引用检查）。
                    ref = sub_ref_name(m)
                    prob = name_problem(ref, "组名")
                    if not prob and ref.startswith(SUB_REF_MARK):
                        prob = "组名「%s」不能以 @ 开头（@ 前缀留给子组引用）" % ref
                    if prob:
                        bad.append("chains.%s 里的子组引用 %r 不合法：%s" % (cname, m, prob))
                        ms.remove(m)
                    continue
                if not isinstance(m, str) or "/" not in m:
                    bad.append("chains.%s 里的成员 %r 要写成 供应商/模型" % (cname, m))
                    ms.remove(m)
                    continue
                if re.search(r"[\x00-\x1f]", m):
                    log("chains.%s 里的 %r 带换行/控制字符，已忽略（这种名字只会把日志和状态页弄花）" % (cname, m))
                    ms.remove(m)
                    continue
                # 名字/模型 → pid/模型：内部统一按 pid 记。前缀不是有效名字的
                # （写错了）原样保留，后面的校验会说清楚哪一条坏。
                ms[ms.index(m)] = to_pid_member(m, nm_pid)
            if not ms:
                bad.append("chains.%s 里一个能用的成员都没有了" % cname)

    # ---- 子组引用（@组名）：悬空的记日志等组建好，成环的报出来并拆掉闭合那一格 ----
    chains_chk = cfg.get("chains") or {}
    for cname, ms in chains_chk.items():
        for m in list(ms):
            if is_sub_ref(m):
                t = sub_ref_name(m)
                if t not in chains_chk:
                    log("chains.%s 引用的子组「%s」还不存在，这一格先跳过（建好那个组后自动生效）"
                        % (cname, t))
    broken = set()
    for _round in range(64):          # 每轮至少拆掉一条引用，边数有限，必定收敛
        cycs = find_group_cycles(cfg)
        if not cycs:
            break
        cyc = cycs[0]
        owner, closer = cyc[-2], cyc[-1]
        ms = chains_chk.get(owner)
        if isinstance(ms, list) and (SUB_REF_MARK + closer) in ms:
            ms.remove(SUB_REF_MARK + closer)
        broken.add(owner)
        bad.append("子组引用成环：%s。子组不许绕回自己，已拆掉「%s」里指向「%s」的那一格引用"
                   % (cycle_text(cyc), owner, closer))
    for cname in broken:
        if not (chains_chk.get(cname) or []):
            bad.append("chains.%s 里一个能用的成员都没有了" % cname)

    if cfg.get("aliases") is not None and not isinstance(cfg.get("aliases"), dict):
        bad.append("aliases 要写成 {别名: 组名} 的对象")
        cfg["aliases"] = {}
    if isinstance(cfg.get("aliases"), dict):
        chains_chk = cfg.get("chains") or {}
        dead_alias = {a: t for a, t in cfg["aliases"].items()
                      if not isinstance(t, str) or t not in chains_chk}
        for a, t in dead_alias.items():
            log("别名「%s」指向的组「%s」不存在，这条别名已忽略" % (a, t))
            cfg["aliases"].pop(a, None)
    # ---- 冷却参数（写错就忽略，别让一个错字让整个服务起不来）
    cd = cfg.get("cooldown")
    if cd is not None and not isinstance(cd, dict):
        log("cooldown 要写成 {错误类型: {base,max,mult}} 的对象，已忽略")
        cfg.pop("cooldown", None)
    # 追加风控词：硬编码词表之外的自定义触发词。写错就当没写，别让服务起不来
    rme = cfg.get("risk_marks_extra")
    if rme is not None and not isinstance(rme, (list, tuple)):
        log("risk_marks_extra 要写成字符串数组，已忽略")
        cfg.pop("risk_marks_extra", None)
    ob = cfg.get("cooldown_by_member")
    if ob is not None:
        if not isinstance(ob, dict):
            log("cooldown_by_member 要写成 {供应商/模型: 秒数或 {base,max}} 的对象，已忽略")
            cfg.pop("cooldown_by_member", None)
        else:
            clean = {}
            for m, v in ob.items():
                if not isinstance(m, str) or "/" not in m:
                    log("cooldown_by_member 的键 %r 要写成 供应商/模型，已忽略" % (m,))
                    continue
                m = to_pid_member(m, nm_pid)
                # NaN/Infinity 是合法 JSON（json.loads 不挑），但 int(NaN) 会炸；
                # 不拦住的话整个热重载每请求崩一次，服务直接瘫痪。
                if isinstance(v, float) and not math.isfinite(v):
                    log("cooldown_by_member.%s 是 NaN/Infinity，已忽略" % m)
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    clean[m] = int(v)
                elif isinstance(v, dict):
                    item = {}
                    for f in ("base", "max", "mult"):
                        x = v.get(f)
                        if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0:
                            item[f] = x
                    if item:
                        clean[m] = item
                else:
                    log("cooldown_by_member.%s 的值看不懂，已忽略" % m)
            cfg["cooldown_by_member"] = clean
    # 单独给某个成员设原地重试次数（Item 457 v3：从成员行「这格设置」进来）。
    # 上限和全局 inline_retry 同一个闸（health.INLINE_RETRY_MAX=5）。
    rt = cfg.get("retry_by_member")
    if rt is not None:
        if not isinstance(rt, dict):
            log("retry_by_member 要写成 {供应商/模型: 次数} 的对象，已忽略")
            cfg.pop("retry_by_member", None)
        else:
            clean = {}
            for m, v in rt.items():
                if not isinstance(m, str) or "/" not in m:
                    log("retry_by_member 的键 %r 要写成 供应商/模型，已忽略" % (m,))
                    continue
                m = to_pid_member(m, nm_pid)
                if isinstance(v, float) and not math.isfinite(v):
                    log("retry_by_member.%s 是 NaN/Infinity，已忽略" % m)
                    continue
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    log("retry_by_member.%s 的值要写成整数次数，已忽略" % m)
                    continue
                clean[m] = max(0, min(int(v), 5))
            cfg["retry_by_member"] = clean
    cc = cfg.get("concurrency_by_member")
    if cc is not None:
        if not isinstance(cc, dict):
            log("concurrency_by_member 要写成 {供应商/模型: 数字} 的对象，已忽略")
            cfg.pop("concurrency_by_member", None)
        else:
            clean = {}
            for m, v in cc.items():
                if not isinstance(m, str) or "/" not in m:
                    log("concurrency_by_member 的键 %r 要写成 供应商/模型，已忽略" % (m,))
                    continue
                m = to_pid_member(m, nm_pid)
                if isinstance(v, float) and not math.isfinite(v):
                    log("concurrency_by_member.%s 是 NaN/Infinity，已忽略" % m)
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    # 1~64：跟全局 max_concurrency 同量级，写 0 或负数等于「不让它跑」，
                    # 这种手滑直接当没填（不限），不然那个模型永远进不去。
                    n = int(v)
                    if n >= 1:
                        clean[m] = min(n, 64)
                    else:
                        log("concurrency_by_member.%s 是 %s，小于 1 当没填（不限）" % (m, n))
                else:
                    log("concurrency_by_member.%s 的值看不懂，已忽略" % m)
            cfg["concurrency_by_member"] = clean
    ft = cfg.get("fail_threshold")
    if ft is not None:
        try:
            cfg["fail_threshold"] = max(1, min(int(ft), 10))
        except Exception:
            log("fail_threshold 要写 1~10 的整数，已按 2 处理")
            cfg["fail_threshold"] = 2
    smt = cfg.get("speed_max_tokens")
    if smt is not None:
        try:
            cfg["speed_max_tokens"] = max(64, min(int(smt), 512))
        except Exception:
            log("speed_max_tokens 要写 64~512 的整数，已按 512 处理")
            cfg["speed_max_tokens"] = 512
    hs = cfg.get("heal_on_success")
    if hs is not None and hs not in ("step", "reset"):
        log("heal_on_success 只能是 step（成功降一级）或 reset（成功即清零），"
            "现在写的是 %r，已按 reset 处理" % (hs,))
        cfg["heal_on_success"] = "reset"
    # 原地重试 / 降权：手改 config.json 把数写歪了也不该拦住启动，clamp 到合法区间。
    # 上限直接用 health 里那一份，别在这儿再抄一遍数字——抄一次就多一个漂移点
    for _k, _lo, _hi, _dflt in (("inline_retry", 0, INLINE_RETRY_MAX, 0),
                                ("inline_retry_wait", 0, INLINE_RETRY_WAIT, 2),
                                ("demote_seconds", 0, 600, 60),
                                # 连续软失败升级（Item 470）：阈值 1~10，窗口 30 秒~6 小时
                                ("soft_fail_streak", 1, 10, 3),
                                ("soft_streak_window", 30, 6 * 3600, 600)):
        _v = cfg.get(_k)
        if _v is None:
            continue
        try:
            cfg[_k] = max(_lo, min(int(_v), _hi))
        except Exception:
            log("%s 要写 %d~%d 的整数，已按 %d 处理" % (_k, _lo, _hi, _dflt))
            cfg[_k] = _dflt
    _cf = cfg.get("chain_fuse")
    if _cf is not None:
        try:
            cfg["chain_fuse"] = max(0, min(int(_cf), 86400))
        except Exception:
            log("chain_fuse 要写 0~86400 的整数（秒），已按 1800 处理")
            cfg["chain_fuse"] = 1800
    else:
        # 键缺省时也得把默认值补上：整组总时限设为 0（文档支持的"不限时"）时，
        # 全靠 fuse 兜底防止一个卡死连接永远占并发槽。以前 DEFAULTS 里的 600
        # 只喂给了页面表单，normalize 不补 → 真正运行时 fuse=0，既无总时限
        # 也无兜底，和词汇表承诺的"保险丝"对不上。
        # 默认 1800 秒：等位是「有额度就等」，10 分钟连一次限流窗口都盖不住。
        cfg["chain_fuse"] = 1800
    # 每个成员的耐心值：手改歪了也不拦启动——能用的留下，看不懂的丢掉
    _tb = cfg.get("timeout_by_member")
    if _tb is not None:
        _live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        _clean = {}
        if isinstance(_tb, dict):
            for _m, _v in _tb.items():
                _m = str(_m or "").strip()
                _m = to_pid_member(_m, nm_pid)
                if _m not in _live:
                    log("timeout_by_member 里的 %r 不在任何组里，已忽略" % (_m,))
                    continue
                if isinstance(_v, (int, float)) and not isinstance(_v, bool):
                    _v = {"silent": _v, "plain_first": _v}
                if not isinstance(_v, dict):
                    log("timeout_by_member.%s 要写成秒数或 {silent,plain_first,request}，"
                        "已忽略" % _m)
                    continue
                _item = {}
                for _f in ("silent", "plain_first", "request"):
                    _x = _v.get(_f)
                    if (isinstance(_x, (int, float)) and not isinstance(_x, bool)
                            and _x > 0):
                        _item[_f] = int(min(_x, 900))
                if _item:
                    _clean[_m] = _item
        else:
            log("timeout_by_member 要写成 {供应商/模型: 秒数或 {...}} 的对象，已忽略")
        cfg["timeout_by_member"] = _clean

    # disabled 是"按组停用"：{"组名": ["供应商/模型", ...]}。
    # 老版本存的是全局数组，这里自动翻译成按组（语义不变：以前就是全停）。
    # 这些问题只用 log 提示、不算 bad —— 它们都能安全纠正，
    # 而 normalize 的 bad 会让"保存"直接失败，没必要为一段历史格式挡住人。
    dis = cfg.get("disabled")
    chains_now = cfg.get("chains") or {}
    if isinstance(dis, list):
        # 旧全局名单存的是「名字/模型」；chains 已是 pid，翻译后比对
        members_off = {to_pid_member(x, nm_pid) for x in dis if isinstance(x, str)}
        cfg["disabled"] = {}
        for gname, ms in chains_now.items():
            keep = [m for m in ms if m in members_off]
            if keep:
                cfg["disabled"][gname] = keep
        if members_off:
            log("disabled 以前是全局名单，已按组自动改写成 %s"
                "（以后请用 {组名: [成员]} 的写法）"
                % json.dumps(cfg["disabled"], ensure_ascii=False))
    elif isinstance(dis, dict):
        clean = {}
        for gname, ms in dis.items():
            if gname not in chains_now:
                log("disabled 里的组「%s」已经不存在了，这一项已忽略" % gname)
                continue
            if not isinstance(ms, list):
                log("disabled.%s 要写成数组 [...]，现在写成了 %s，已忽略"
                    % (gname, type(ms).__name__))
                continue
            live = set(chains_now[gname])
            keep = []
            for m in ms:
                if not isinstance(m, str):
                    continue
                m = to_pid_member(m, nm_pid)
                if m not in live:
                    log("disabled.%s 里的 %r 不在这组里，已忽略" % (gname, m))
                    continue
                if m not in keep:
                    keep.append(m)
            if keep:
                clean[gname] = keep
        cfg["disabled"] = clean
    elif dis is not None:
        log("disabled 要写成 {组名: [成员]} 的对象（旧版是全局数组），"
            "现在写成了 %s，已忽略" % type(dis).__name__)
        cfg["disabled"] = {}
    # 思考打转防范（Item 518）：老配置没这两个键就按默认补，阈值钳进合法区间
    if not isinstance(cfg.get("loop_guard"), bool):
        cfg["loop_guard"] = True
    try:
        _lg_thr = int(cfg.get("loop_repeat_threshold"))
    except (TypeError, ValueError):
        _lg_thr = 3
    cfg["loop_repeat_threshold"] = max(2, min(12, _lg_thr))
    apply_thinking_mode(cfg)
    return cfg, bad


# ------------------------------------------------------------ 思考处理模式
# 页面只暴露一个「思考处理」单选（标准/纯净/兼容），把 6 个旧开关收敛掉。
# 内部仍用旧键运行（那些链路全部冒烟过），模式 → 键的映射在这里统一覆写；
# 低频高级项（思考字段名、历史思考回传）页面不显示，config.json 手改可用。

THINKING_MODES = ("standard", "pure", "compat")


def thinking_mode_of(cfg):
    m = str(cfg.get("thinking_mode") or "").lower()
    if m in THINKING_MODES:
        return m
    # 旧配置迁移：按旧键的显著状态推导模式
    if cfg.get("drop_thinking"):
        return "pure"
    if cfg.get("merge_reasoning_content"):
        return "compat"
    return "standard"


def apply_thinking_mode(cfg):
    """模式 → 内部生效键的统一映射。旧配置只覆写与模式强冲突的两个键
    （drop/merge）；其余与思考显示相关的高级键保留原值，不必覆盖用户
    显式改过的值。"""
    m = thinking_mode_of(cfg)
    cfg["thinking_mode"] = m
    if m == "pure":
        cfg["drop_thinking"] = True
        cfg["merge_reasoning_content"] = False
    elif m == "compat":
        cfg["drop_thinking"] = False
        cfg["merge_reasoning_content"] = True
    else:
        cfg["drop_thinking"] = False
        cfg["merge_reasoning_content"] = False
    return m


# ------------------------------------------------------------ 状态页的「设置」

# 页面能改的项。白名单：前端就算乱塞别的键，也写不进 config.json。
UI_KEYS = ("loop_guard", "loop_repeat_threshold", "listen_port", "listen_key", "providers", "chains", "aliases",
           "default_chain", "silent_timeout", "plain_first_timeout",
           "request_timeout", "chain_timeout", "queue_timeout",
           "max_concurrency", "open_browser", "show_prompt",
           "split_embedded_think", "listen_key_auto", "reasoning_field",
           "drop_thinking", "keep_reasoning_in_history", "merge_reasoning_content",
           "thinking_mode", "dsml_wakeup",
           "disabled", "cooldown", "cooldown_by_member", "concurrency_by_member",
           "fail_threshold", "heal_on_success", "speed_max_tokens",
           "speed_think_headroom", "session_affinity",
           # 抖动降权（2026-11-20 批二）
           "demote_seconds",
           # 连续软失败升级（Item 470）：反复 5xx 不再无限当「抖一下」
           "soft_fail_streak", "soft_streak_window",
           # 抖动时同一成员原地重试（2026-11-20 批四）
           "inline_retry", "inline_retry_wait",
           # 单独给某个成员设原地重试次数（Item 457 v3）
           "retry_by_member",
           # 风控词追加表（2026-11-23）
           "risk_marks_extra",
           # 每个成员的耐心值 + 整组保险丝（2026-11-20 批三）
           "timeout_by_member", "chain_fuse",
           # 工具调用先扣住、攒完整再放（2026-12-12）
           "hold_tool_calls",
           "tool_markup_repair",
           # 系统提示词注入（嘱咐）（2026-11-24）
           "system_inject", "system_inject_by_chain")

DEFAULTS = {
    "listen_port": 18800, "max_concurrency": 64, "queue_timeout": 30,
    # 连续失败 2 次才冷却：免费池抖动多，一次抖动就冻起来等于少一个可用成员
    "fail_threshold": 2, "speed_max_tokens": 512,
    "silent_timeout": 45, "plain_first_timeout": 90,
    "request_timeout": 360, "chain_timeout": 0,
    "session_affinity": True,
    "dsml_wakeup": True,
    # 抖动降权：这段时间它排在队尾，不记故障；0 = 关掉降权
    "demote_seconds": 60,
    # 连续软失败几次就按真失败记账（反复 5xx/断流的升级上限）；窗口是「连续」的判定时长
    "soft_fail_streak": 3, "soft_streak_window": 600,
    # 抖动时同一成员原地重试几次再换人：0 = 关掉（一抖就换人）
    "inline_retry": 0, "inline_retry_wait": 2,
    # 正文遇到断流或临时故障时，在同一条流里换人续写。
    "continue_on_truncate": True,
    # 工具调用在完整交付前可以重新生成，先唤醒一次，再交给同组成员。
    "hold_tool_calls": True,
    # 正文里的非标工具调用标记：认出来就换成真的 tool_calls。
    "tool_markup_repair": True,
    # 思考打转防范（Item 518）：全局开关默认开；同段思考连续重复 3 次才动手
    "loop_guard": True, "loop_repeat_threshold": 3,
    # 整组保险丝（chain_timeout=0 时才生效）：只防"卡死的连接永远占着并发槽"。
    # 默认半小时——等位是「还有希望就一直等」，10 分钟连一次限流窗口都盖不住
    "chain_fuse": 1800,
    # 系统提示词注入（嘱咐）
    "system_inject": {},
    "system_inject_by_chain": {},
}

NAME_BAD = re.compile(r"[/\\<>\"\']")     # 组名/供应商名里出现这些，拼出来的成员没法解析
NAME_MAX = 64                              # 名字还要当模型名用，太长客户端会截断


def name_problem(name, what="组名"):
    """名字能不能用来拼成员名 / 当模型名。返回一句人话，没问题返回空串。"""
    if not name:
        return "%s不能空着" % what
    if len(name) > NAME_MAX:
        return "%s「%s…」太长了（最多 %d 个字）" % (what, name[:12], NAME_MAX)
    if re.search(r"[\x00-\x1f]", name):
        return "%s里不能有换行、制表符这类控制字符" % what
    hit = NAME_BAD.search(name)
    if hit:
        return "%s「%s」里不能含 %s 这几个字符" % (what, name, hit.group(0))
    return ""


def mask_secret(s):
    """掩码：sk-abcdefgh12345678 → sk-abc…5678。太短的只留最后 4 位。"""
    s = (s or "").strip()
    if not s:
        return ""
    if len(s) <= 10:
        return "••••" + s[-4:]
    return s[:6] + "…" + s[-4:]


# ------------------------------------------------------------ 供应商身份证（pid）
# providers 的键仍然是「名字」——人看它、客户端写它、页面显示它。但每家多带一个
# 稳定 pid，成员串在内部一律写成 pid/模型。这样「改名」只动 providers 的键，
# pid 一动不动：测速、健康/冷却、快照、并发自学值、停用名单、置顶、调用记录
# 全都按 pid 记，改名再也不会静默丢配置或断历史。
# 客户端和页面完全看不到 pid：进来时名字→pid，出去时 pid→名字，就在边界上翻一次。
PID_RE = re.compile(r"^p_[0-9a-f]{8}$")


def new_pid(taken=()):
    """发一个新的 pid。撞了就再抽一个（taken 是已占用的集合）。"""
    while True:
        p = "p_" + secrets.token_hex(4)
        if p not in taken:
            return p


def pid_map(cfg):
    """名字 → pid。"""
    out = {}
    for name, c in ((cfg or {}).get("providers") or {}).items():
        if isinstance(c, dict) and PID_RE.match(str(c.get("pid") or "")):
            out[name] = c["pid"]
    return out


def name_map(cfg):
    """pid → 名字。"""
    return {p: n for n, p in pid_map(cfg).items()}


def to_pid_member(m, nm_pid):
    """把「名字/模型」翻成「pid/模型」。已经是 pid 开头就原样返回；
    前缀既不是名字也不是 pid（写错了）也原样返回，交给校验去报错。"""
    if not isinstance(m, str) or "/" not in m:
        return m
    pre, rest = m.split("/", 1)
    if PID_RE.match(pre):
        return m
    p = nm_pid.get(pre)
    return (p + "/" + rest) if p else m


def to_name_member(m, pid_name):
    """把「pid/模型」翻回「名字/模型」，给页面和客户端看。"""
    if not isinstance(m, str) or "/" not in m:
        return m
    pre, rest = m.split("/", 1)
    n = pid_name.get(pre)
    return (n + "/" + rest) if n else m


def _public_system_inject():
    """下发给页面的预设注入。文案**从没配过**（键不存在）→ 先摆上默认文案，
    让页面直接显示成可编辑的实字，用户能改能删；一旦配过（包括被删成空串）
    就照配置里存的显示。

    关键区别：用「键是否存在」区分"没设过"和"用户删空了"。若按"空串就填默认"
    处理，用户删光文案保存后一轮询默认文案又冒回来——等于删不掉。

    注入逻辑同样按这个口径判断（thinking._preset_text）：键不存在就用默认
    文案真的发出去，所以页面上看到什么字，发出去的就是什么字。"""
    si = CONFIG.get("system_inject") if isinstance(CONFIG.get("system_inject"), dict) else {}
    on = bool(si.get("on"))
    text = si.get("text")
    if text is None:
        text = INJECT_DEFAULT_TEXT
    return {"on": on, "text": text}


def public_config():
    """给页面看的配置。密钥本身绝不下发，只给掩码和「有没有」。"""
    provs = {}
    for name, c in (CONFIG.get("providers") or {}).items():
        c = c if isinstance(c, dict) else {}
        provs[name] = {"pid": c.get("pid") or "", "base": c.get("base") or "",
                       "label": c.get("label") or "",
                       "protocol": c.get("protocol") or "",
                       "key_set": bool(c.get("key")),
                       "key_mask": mask_secret(c.get("key"))}
    sp = CONFIG.get("show_prompt", "short")
    return {
        "listen_port": CONFIG.get("listen_port") or 18800,
        "listen_key_set": bool((CONFIG.get("listen_key") or "").strip()),
        "listen_key_mask": mask_secret(CONFIG.get("listen_key")),
        "listen_key_auto": bool(CONFIG.get("listen_key_auto")),
        "providers": provs,
        "chains": {k: list(v) for k, v in (CONFIG.get("chains") or {}).items()},
        # pid → 名字：页面拿它把内部 pid/模型 显示成 名字/模型
        "pid_names": name_map(CONFIG),
        "aliases": dict(CONFIG.get("aliases") or {}),
        "default_chain": CONFIG.get("default_chain") or "",
        "max_concurrency": CONFIG.get("max_concurrency") or 64,
        "queue_timeout": CONFIG.get("queue_timeout") or 30,
        "silent_timeout": CONFIG.get("silent_timeout") or 45,
        "plain_first_timeout": CONFIG.get("plain_first_timeout") or 90,
        "request_timeout": CONFIG.get("request_timeout") or 360,
        # 0 是合法值（整组不限），别用 or 120——那样 0 会被悄悄改成 120，人还以为生效了
        "chain_timeout": (0 if CONFIG.get("chain_timeout") is None
                          else CONFIG.get("chain_timeout")),
        "show_prompt": "full" if sp is True else ("off" if sp in (False, "off", "none") else "short"),
        "open_browser": CONFIG.get("open_browser", True),
        "split_embedded_think": CONFIG.get("split_embedded_think", True),
        "reasoning_field": (CONFIG.get("reasoning_field") or "reasoning_content"),
        "drop_thinking": CONFIG.get("drop_thinking", False),
        "keep_reasoning_in_history": CONFIG.get("keep_reasoning_in_history", False),
        "merge_reasoning_content": CONFIG.get("merge_reasoning_content", False),
        "thinking_mode": thinking_mode_of(CONFIG),
        "dsml_wakeup": CONFIG.get("dsml_wakeup", True),
        "loop_guard": bool(CONFIG.get("loop_guard", True)),
        "loop_repeat_threshold": int(CONFIG.get("loop_repeat_threshold") or 3),
        "disabled": {g: list(v) for g, v in (CONFIG.get("disabled") or {}).items() if v},
        # 下发"合并后的实际生效值"，页面上看到的就是真的在用的
        "cooldown": cooldown_table(CONFIG),
        "cooldown_by_member": dict(CONFIG.get("cooldown_by_member") or {}),
        "concurrency_by_member": dict(CONFIG.get("concurrency_by_member") or {}),
        "fail_threshold": fail_threshold(CONFIG),
        "heal_on_success": CONFIG.get("heal_on_success") or "reset",
        "risk_marks_extra": list(CONFIG.get("risk_marks_extra") or ()),
        "speed_max_tokens": speed_max_tokens(CONFIG),
        "speed_think_headroom": bool(CONFIG.get("speed_think_headroom")),
        # 下发实际生效值（clamp 过的），页面上看到的和真在跑的一致
        "demote_seconds": demote_seconds(CONFIG),
        "inline_retry": inline_retry_policy(CONFIG)[0],
        "inline_retry_wait": int(inline_retry_policy(CONFIG)[1]),
        # 软失败连续计数阈值与窗口：下发 clamp 后的实际生效值，页面才不会出现 null
        "soft_fail_streak": soft_fail_streak(CONFIG),
        "soft_streak_window": soft_streak_window(CONFIG),
        # 每个成员的耐心值（只配过的下发，没配的吃全局默认；页面按"缺省"显示）
        "timeout_by_member": {m: dict(v) for m, v in
                              (CONFIG.get("timeout_by_member") or {}).items()
                              if isinstance(v, dict)},
        # 每个成员的单独重试次数（只配过的下发，没配的吃全局）
        "retry_by_member": {m: int(v) for m, v in
                             (CONFIG.get("retry_by_member") or {}).items()
                             if isinstance(v, (int, float)) and not isinstance(v, bool)},
        "chain_fuse": int(CONFIG.get("chain_fuse") or 0),
        "hold_tool_calls": bool(CONFIG.get("hold_tool_calls", True)),
        "tool_markup_repair": bool(CONFIG.get("tool_markup_repair", True)),
        # 系统提示词注入（嘱咐）
        # 预设文案：从没配过时下发默认文案作为框里的真实内容（可编辑），不是
        # placeholder——placeholder 是灰的、点不到，用户没法直接改默认。
        "system_inject": _public_system_inject(),
        # expose（暴露给下游）永远下发：老配置里没这个键就按默认 true 补上，
        # 页面拿到的每个组都带得上这个开关；balance（均衡负载）同一模板：
        # 老配置没这个键按默认 false 补上
        "system_inject_by_chain": {k: {**dict(v), "expose": bool(v.get("expose", True)),
                                       "balance": bool(v.get("balance", False))}
                                   for k, v in
                                   (CONFIG.get("system_inject_by_chain") or {}).items()
                                   if isinstance(v, dict)},
    }


def config_from_ui(raw, old):
    """
    前端表单 → 可以直接写盘的 config。
    返回 (cfg, 错误[], 提醒[])。有错误就一个字节都不写。
    密钥的特殊约定：传空字符串 = 沿用旧的；key_clear=true = 清空。
    """
    errs, warns = [], []
    if not isinstance(raw, dict):
        return None, ["提交的内容不是对象"], []

    def num(key, lo, hi, cast, label, must=False):
        v = raw.get(key)
        if v in ("", None):
            if must:
                errs.append("%s 不能空着" % label)
                return None
            return DEFAULTS.get(key)
        try:
            v = cast(v)
        except Exception:
            errs.append("%s 要填数字，现在填的是 %r" % (label, raw.get(key)))
            return None
        if not (lo <= v <= hi):
            errs.append("%s 要在 %s ~ %s 之间" % (label, lo, hi))
            return None
        return v

    cfg = {}
    cfg["listen_port"] = num("listen_port", 1, 65535, int, "端口", must=True)
    cfg["max_concurrency"] = num("max_concurrency", 1, 1000, int, "同时进行的请求数", must=True)
    for k, label, lo in (("queue_timeout", "排队最多等", 1),
                         ("silent_timeout", "流式首字超时", 1),
                         ("plain_first_timeout", "非流式首字超时", 1),
                         ("request_timeout", "单次读取超时", 1),
                         # 整组总时限允许 0 = 不限（慢模型不被前面的人吃光时间）
                         ("chain_timeout", "整组总时限", 0)):
        cfg[k] = num(k, lo, 3600, float, label)
        if cfg[k] is not None:
            cfg[k] = int(cfg[k]) if float(cfg[k]).is_integer() else cfg[k]

    raw_key = raw.get("listen_key")
    if raw.get("listen_key_clear"):
        cfg["listen_key"] = ""
        cfg["listen_key_auto"] = False
    else:
        old_listen = (old.get("listen_key") or "").strip()
        s = raw_key.strip() if isinstance(raw_key, str) else ""
        if s and s == mask_secret(old_listen):
            s = ""          # 掩码原样传回来 = 页面上没动过，沿用旧的
            if old_listen:
                warns.append("接口口令提交的值和掩码长得一样，已当作没改动沿用旧口令；"
                             "如果你真要把口令设成这个字符串，换个写法再存")
        cfg["listen_key"] = s or old_listen
        # 用户亲手粘了新口令 → 「程序自动生成」的标记就不作数了；
        # 掩码原样传回（没动过）或留空 → 保持原标记
        cfg["listen_key_auto"] = bool(old.get("listen_key_auto")) and not s

    # ---- 供应商
    old_provs = old.get("providers") or {}
    # 老 pid → 老名字：页面提交里每家都带着自己的 pid（身份证号），
    # 改名只动名字键，pid 必须原样带过——按 pid 找老配置，才不会把
    # 改名当成"新供应商"，弄丢 base/key 的继承关系。
    old_by_pid = {}
    for oname, oc in old_provs.items():
        if isinstance(oc, dict) and PID_RE.match(str(oc.get("pid") or "")):
            old_by_pid[oc["pid"]] = oc
    # 兜底：老配置还没 pid（第一次升级），按名字对上
    old_by_name = {n: c for n, c in old_provs.items() if isinstance(c, dict)}
    provs_in = raw.get("providers")
    if not isinstance(provs_in, dict) or not provs_in:
        errs.append("至少要留一个供应商")
        provs_in = {}
    provs = {}
    seen_pids = {}
    for name, p in provs_in.items():
        name = str(name or "").strip()
        p = p if isinstance(p, dict) else {}
        if not name:
            errs.append("有个供应商名字空着")
            continue
        prob = name_problem(name, "供应商名")
        if prob:
            errs.append(prob)
            continue
        base = str(p.get("base") or "").strip()
        if not base:
            errs.append("供应商「%s」没填接口地址" % name)
        elif not re.match(r"^https?://", base):
            errs.append("供应商「%s」的地址要以 http:// 或 https:// 开头" % name)
        label = str(p.get("label") or "").strip()
        # 按提交里带的 pid 认老配置；pid 不认识（新加的/旧格式）再按名字认
        opid = str(p.get("pid") or "")
        oldp = old_by_pid.get(opid) if opid and PID_RE.match(opid) else None
        if oldp is None:
            oldp = old_by_name.get(name) or {}
        if p.get("key_clear"):
            key = ""
        else:
            newkey = p.get("key")
            s = newkey.strip() if isinstance(newkey, str) else ""
            if s and s == mask_secret(oldp.get("key") or ""):
                s = ""      # 掩码原样传回来 = 页面上没动过，沿用旧的
                if oldp.get("key"):
                    warns.append("供应商「%s」提交的密钥和掩码长得一样，已当作没改动沿用旧密钥；"
                                 "如果你真要把密钥设成这个字符串，换个写法再存" % name)
            key = s or (oldp.get("key") or "")
        item = {"base": base, "key": key}
        if label:
            item["label"] = label
        # cache_breakpoints 是 provider 级高级开关（打 Anthropic 提示缓存断点）：
        # 页面没有控件，提交里没有就从旧配置继承，别把用户手改的配置洗掉
        cb = p.get("cache_breakpoints")
        if cb is None:
            cb = oldp.get("cache_breakpoints")
        if cb:
            item["cache_breakpoints"] = True
        # protocol：这家上游说哪种话。空/缺省 = openai（兼容现在所有配置）；
        # 填 anthropic 表示走 /v1/messages 原生协议（请求/响应由 anthropic_compat 转）。
        pr = p.get("protocol")
        if pr is None:
            pr = oldp.get("protocol")
        if isinstance(pr, str) and pr.strip().lower() in ("openai", "anthropic"):
            item["protocol"] = pr.strip().lower()
        # pid 的继承：优先信提交里带的；没有就沿用按名字/按 pid 认出的老 pid；
        # 都没有（真新家）发新号。同一 pid 被两家提交带上时，后到的重新发号，
        # 不然 normalize 里又要对齐一遍。
        if opid and PID_RE.match(opid):
            item["pid"] = opid
        elif oldp.get("pid") and PID_RE.match(str(oldp.get("pid"))):
            item["pid"] = oldp["pid"]
        else:
            item["pid"] = new_pid(seen_pids)   # 真新家：现场发号
        if item.get("pid") in seen_pids:
            item["pid"] = new_pid(seen_pids)
        seen_pids.setdefault(item.get("pid"), name)
        provs[name] = item

    # ---- 路由组
    chains_in = raw.get("chains")
    if not isinstance(chains_in, dict):
        errs.append("路由组数据格式不对")
        chains_in = {}
    chains = {}
    for gname, members in chains_in.items():
        gname = str(gname or "").strip()
        if not gname:
            errs.append("有个路由组名字空着")
            continue
        prob = name_problem(gname, "组名")
        if prob:
            errs.append(prob)
            continue
        if gname.startswith(SUB_REF_MARK):
            errs.append("组名「%s」不能以 @ 开头（@ 前缀留给子组引用）" % gname)
            continue
        if isinstance(members, str):
            members = [members]
        if not isinstance(members, list) or not members:
            errs.append("路由组「%s」里一个模型都没有" % gname)
            continue
        picked = []
        for m in members:
            m = m.strip() if isinstance(m, str) else ""
            if not m:
                continue
            if is_sub_ref(m):
                # 子组引用 @组名：子组必须已经是一个独立的路由组；
                # 指向的组存不存在、有没有成环，等所有组都收完统一查。
                ref = sub_ref_name(m)
                prob = name_problem(ref, "组名")
                if not prob and ref.startswith(SUB_REF_MARK):
                    prob = "组名「%s」不能以 @ 开头（@ 前缀留给子组引用）" % ref
                if prob:
                    errs.append("组「%s」里的子组引用「%s」不合法：%s" % (gname, m, prob))
                    continue
                if m in picked:
                    warns.append("组「%s」里的子组引用「%s」重复了，已自动去掉重复的那项" % (gname, m))
                    continue
                picked.append(m)
                continue
            if "/" not in m:
                errs.append("组「%s」里的「%s」要写成 供应商/模型" % (gname, m))
                continue
            # 页面提交的是「pid/模型」（页面内部全按 pid 记）；
            # 手改/脚本可能还是「名字/模型」。这里统一翻成 pid 再校验。
            mp = to_pid_member(m, pid_map({"providers": provs}))
            pn, mn = mp.split("/", 1)
            if pn not in [c.get("pid") for c in provs.values()]:
                errs.append("组「%s」里的「%s」用到了不存在的供应商「%s」" % (gname, m, pn))
                continue
            if not mn.strip():
                errs.append("组「%s」里的「%s」没写模型名" % (gname, m))
                continue
            if mp in picked:
                warns.append("组「%s」里 %s 重复了，已自动去掉重复的那项" % (gname, m))
                continue
            picked.append(mp)
        if picked:
            chains[gname] = picked
        elif gname not in chains:
            errs.append("组「%s」改完之后是空的" % gname)

    # ---- 子组引用（@组名）统一对账：子组必须已是独立组，引用不许成环 ----
    for gname, ms in chains.items():
        for m in ms:
            if is_sub_ref(m):
                t = sub_ref_name(m)
                if t not in chains:
                    errs.append("组「%s」引用的子组「%s」不存在。子组要先把那个组建出来，"
                                "再作为子组加进来" % (gname, t))
    for cyc in find_group_cycles({"chains": chains}):
        errs.append("子组引用成环：%s。子组不许绕回自己，去掉一些引用再保存"
                    % cycle_text(cyc))

    # ---- 别名 / 默认组
    aliases_in = raw.get("aliases")
    if not isinstance(aliases_in, dict):
        aliases_in = {}
    aliases = {}
    for a, t in aliases_in.items():
        a, t = str(a or "").strip(), str(t or "").strip()
        if not a:
            continue
        if t not in chains:
            errs.append("别名「%s」指向的组「%s」不存在" % (a, t))
            continue
        prob = name_problem(a, "别名")
        if prob:
            errs.append(prob)
            continue
        if a in chains:
            # 先查组名再查别名的解析顺序是定死的，重名别名就是永远命不中的死配置
            errs.append("别名「%s」跟一个路由组重名，客户端写这个名字时永远走组。换个名字" % a)
            continue
        aliases[a] = t

    if not errs:
        seen = {}
        for gname in chains:
            k = _fold(gname)
            if k in seen:
                warns.append("组「%s」和「%s」只在大小写/空格/下划线上有差别，"
                             "客户端写模糊的名字时可能打到另一个组"
                             % (seen[k], gname))
            else:
                seen[k] = gname
    if not chains and not errs:
        # 全部组被删光时，磁盘上就只剩一个空配置，重启后客户端每个请求都 400。
        # 页面上"删除组"是正常操作，但删到最后一个要拦住。
        errs.append("至少要留一个路由组。一个都不留的话，客户端发来的请求会全部报错；"
                    "真想清空请手动改 config.json")
    dflt = str(raw.get("default_chain") or "").strip()
    if dflt and dflt not in chains:
        errs.append("默认组「%s」不存在" % dflt)
        dflt = ""
    if not dflt and chains:
        dflt = next(iter(chains))

    sp = raw.get("show_prompt", "short")
    if sp in (True, "full", "true"):
        cfg["show_prompt"] = True
    elif sp in (False, "off", "none", "false"):
        cfg["show_prompt"] = False
    else:
        cfg["show_prompt"] = "short"
    cfg["open_browser"] = bool(raw.get("open_browser", True))
    # 会话亲和：同一会话尽量打同一个成员，让上游隐式提示缓存命中。默认开。
    # 页面没有控件，提交里永远没有这个键——不继承旧值的话，手改 config.json
    # 设的 false 一保存就被洗回 true
    cfg["session_affinity"] = bool(raw.get("session_affinity",
                                           old.get("session_affinity", True)))
    cfg["split_embedded_think"] = bool(raw.get("split_embedded_think", True))
    # DSML 残片自动唤醒：模型想调工具、标记没发干净就收场时，再要一次「接着说」。
    # 默认开——它只在「整轮只剩残片、没有任何产出」时触发，正常轮碰不到。
    cfg["dsml_wakeup"] = bool(raw.get("dsml_wakeup", old.get("dsml_wakeup", True)))
    for key in ("hold_tool_calls", "continue_on_truncate", "tool_markup_repair"):
        cfg[key] = bool(raw.get(key, old.get(key, True)))
    # 思考打转防范（Item 518）：全局开关默认开；重复阈值钳 2 ~ 12
    cfg["loop_guard"] = bool(raw.get("loop_guard", old.get("loop_guard", True)))
    _lg_thr = raw.get("loop_repeat_threshold")
    if _lg_thr is None:
        _lg_thr = old.get("loop_repeat_threshold", 3)
    try:
        _lg_thr = int(_lg_thr)
    except Exception:
        errs.append("思考打转防范的重复阈值要填整数")
        _lg_thr = None
    if _lg_thr is not None and not (2 <= _lg_thr <= 12):
        errs.append("思考打转防范的重复阈值要在 2 ~ 12 之间")
        _lg_thr = None
    if _lg_thr is not None:
        cfg["loop_repeat_threshold"] = _lg_thr
    # 思考处理：页面只传模式单选（thinking_mode），drop/merge 两个键由
    # normalize 里的 apply_thinking_mode 按模式覆写。低频高级项页面不显示，
    # 从旧配置继承——用户手改 config.json 的值不会被页面保存冲掉。
    tm = str(raw.get("thinking_mode") or "").lower()
    cfg["thinking_mode"] = tm if tm in THINKING_MODES else "standard"
    cfg["reasoning_field"] = ("reasoning" if raw.get("reasoning_field") == "reasoning"
                              else (old.get("reasoning_field") or "reasoning_content"))
    cfg["keep_reasoning_in_history"] = bool(old.get("keep_reasoning_in_history", False))

    cfg["providers"] = provs
    cfg["chains"] = chains
    cfg["aliases"] = aliases
    if dflt:
        cfg["default_chain"] = dflt

    if errs:
        return None, errs, warns

    # 再过一遍 normalize：万一上面漏了什么写法，这里还有一道，宁可报错也不写坏文件。
    cfg, bad = normalize(cfg)
    if bad:
        return None, bad, warns

    # ---- 停用名单（按组）
    # 只认「现在真的还在这个组里」的成员。改过组名或删过成员之后，
    # 老名单里会留一堆已经不存在、永远匹配不上的 id，越攒越长。
    if "disabled" in raw:
        dis_in = raw.get("disabled")
    else:
        # 没带这个字段（脚本 / 旧页面缓存）时沿用磁盘上的，而不是当成"全部启用"
        dis_in = old.get("disabled") or {}
    dis = {}
    # 名字/模型 → pid/模型（老脚本可能还提交名字前缀）
    nm_pid_now = pid_map(cfg)
    if isinstance(dis_in, list):
        # 老页面传来的全局数组：翻译成"这些成员在哪个组就停哪个组"
        want = {to_pid_member(x, nm_pid_now) for x in dis_in if isinstance(x, str)}
        for gname, ms in (cfg.get("chains") or {}).items():
            keep = [m for m in ms if m in want]
            if keep:
                dis[gname] = keep
    elif isinstance(dis_in, dict):
        for gname, ms in dis_in.items():
            gname = str(gname or "").strip()
            if gname not in (cfg.get("chains") or {}):
                warns.append("停用名单里的组「%s」不存在，已忽略" % gname)
                continue
            if not isinstance(ms, list):
                errs.append("组「%s」的停用名单要写成数组" % gname)
                continue
            keep = []
            for m in ms:
                m = m.strip() if isinstance(m, str) else ""
                if not m:
                    continue
                m = to_pid_member(m, nm_pid_now)
                if m not in cfg["chains"][gname]:
                    warns.append("组「%s」里没有 %s，停用名单里这一项已忽略" % (gname, m))
                    continue
                if m not in keep:
                    keep.append(m)
            if keep:
                if len(keep) >= len(cfg["chains"][gname]):
                    warns.append("组「%s」的成员全被停用了，请求会直接报错——"
                                 "留一个能用的更保险" % gname)
                dis[gname] = keep
    else:
        errs.append("停用名单格式不对：要写成 {组名: [成员]}")
    cfg["disabled"] = dis

    # ---- 冷却与恢复
    cd = {}
    cd_in = raw.get("cooldown")
    if cd_in is None:
        # 没带就沿用磁盘上的（脚本/旧页面提交不该把冷却表清回默认值）
        cd_in = old.get("cooldown") or {}
    cd_in = cd_in if isinstance(cd_in, dict) else {}
    for k in ("risk", "quota", "auth", "transient", "missing", "request", "other"):
        v = cd_in.get(k)
        if not isinstance(v, dict):
            continue
        item = {}
        for f, lo, hi, unit in (("base", 1, 86400, "起始秒数"),
                                ("max", 1, 604800, "封顶秒数"),
                                ("mult", 1, 10, "每次倍数")):
            try:
                x = float(v.get(f))
            except Exception:
                errs.append("冷却「%s」的%s要填数字" % (k, unit))
                continue
            if not (lo <= x <= hi):
                errs.append("冷却「%s」的%s要在 %s ~ %s 之间" % (k, unit, lo, hi))
                continue
            item[f] = x if f == "mult" else int(x)
        if "base" in item and "max" in item and item["max"] < item["base"]:
            errs.append("冷却「%s」的封顶不能比起始还短" % k)
        if item:
            cd[k] = item
    if cd:
        cfg["cooldown"] = cd

    # 单独给某个模型设冷却：页面上填秒数；配置文件里还允许 {base,max,mult}
    ovs = {}
    ov_in = raw.get("cooldown_by_member")
    if ov_in is None:
        # 没带这个字段就沿用磁盘上的：脚本/旧页面提交时不该把单独冷却悄悄清掉
        ov_in = old.get("cooldown_by_member") or {}
    if isinstance(ov_in, dict):
        live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        for m, v in ov_in.items():
            m = str(m or "").strip()
            m = to_pid_member(m, nm_pid_now)
            if m not in live:
                warns.append("单独冷却里的「%s」不在任何组里，已忽略" % m)
                continue
            if isinstance(v, dict):
                item = {}
                for f in ("base", "max", "mult"):
                    x = v.get(f)
                    if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0:
                        item[f] = x
                if item:
                    ovs[m] = item
                continue
            try:
                sec = int(float(v))
            except Exception:
                errs.append("「%s」的单独冷却要填整数秒" % m)
                continue
            if not (1 <= sec <= 604800):
                errs.append("「%s」的单独冷却要在 1 ~ 604800 秒（7 天）之间" % m)
                continue
            ovs[m] = sec
    if ovs:
        cfg["cooldown_by_member"] = ovs

    # 单独给某个成员设原地重试次数（Item 457 v3：成员行「这格设置」）。
    rt_in = raw.get("retry_by_member")
    if rt_in is None:
        rt_in = old.get("retry_by_member") or {}
    rt_out = {}
    if isinstance(rt_in, dict):
        live_rt = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        for m, v in rt_in.items():
            m = str(m or "").strip()
            m = to_pid_member(m, nm_pid_now)
            if m not in live_rt:
                warns.append("单独重试里的「%s」不在任何组里，已忽略" % m)
                continue
            try:
                n = int(float(v))
            except Exception:
                errs.append("「%s」的单独重试次数要填整数" % m)
                continue
            if not (0 <= n <= 5):
                errs.append("「%s」的单独重试次数要在 0 ~ 5 之间" % m)
                continue
            rt_out[m] = n
    if rt_out:
        cfg["retry_by_member"] = rt_out
    elif raw.get("retry_by_member") is not None:
        # 页面主动清空了：别让磁盘上的旧值复活
        cfg.pop("retry_by_member", None)

    # 单独给某个模型设并发上限：几个请求同时打它。1 就是「一次只跑一个」。
    # 自学值不在这里，单独存 concurrency.json——人填的是约束，系统学的是观察，
    # 混在一个文件里，保存时会互相踩。
    ccs = {}
    cc_in = raw.get("concurrency_by_member")
    if cc_in is None:
        cc_in = old.get("concurrency_by_member") or {}
    if isinstance(cc_in, dict):
        live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        for m, v in cc_in.items():
            m = str(m or "").strip()
            m = to_pid_member(m, nm_pid_now)
            if m not in live:
                warns.append("并发上限里的「%s」不在任何组里，已忽略" % m)
                continue
            if isinstance(v, dict):
                v = v.get("cap")
            try:
                n = int(float(v))
            except Exception:
                errs.append("「%s」的并发上限要填整数" % m)
                continue
            if not (1 <= n <= 64):
                errs.append("「%s」的并发上限要在 1 ~ 64 之间" % m)
                continue
            ccs[m] = n
    if ccs:
        cfg["concurrency_by_member"] = ccs
    elif raw.get("concurrency_by_member") is not None:
        # 页面主动把整张表清空了，别让磁盘上的旧值复活
        cfg.pop("concurrency_by_member", None)

    thr_in = raw.get("fail_threshold")
    if thr_in is None or thr_in == "":
        thr_in = old.get("fail_threshold") or 1     # 没带就沿用旧值
    try:
        thr = int(thr_in)
    except Exception:
        errs.append("「连续失败几次才冷却」要填整数")
        thr = 2
    if not (1 <= thr <= 10):
        errs.append("「连续失败几次才冷却」要在 1 ~ 10 之间")
        thr = 2
    cfg["fail_threshold"] = thr
    hs_in = raw.get("heal_on_success")
    if hs_in is None or hs_in == "":
        hs_in = old.get("heal_on_success") or "reset"
    cfg["heal_on_success"] = "step" if hs_in == "step" else "reset"
    smt_in = raw.get("speed_max_tokens")
    if smt_in is None or smt_in == "":
        smt_in = old.get("speed_max_tokens") or 512
    try:
        smt = int(smt_in)
    except Exception:
        errs.append("「测速请求最多输出」要填整数")
        smt = 512
    if not (64 <= smt <= 512):
        errs.append("「测速请求最多输出」要在 64 ~ 512 之间（太小量不准，太大会费额度）")
        smt = 512
    cfg["speed_max_tokens"] = smt
    cfg["speed_think_headroom"] = bool(raw.get("speed_think_headroom", False))

    # ---- 全挂后回头重扫 / 抖动降权 ----
    # 页面只放前两个（常用）；后两个是技术项，手改 config.json 即可，
    # 页面保存时从旧配置继承，不会被表单覆盖掉
    def _int_key(key, lo, hi, dflt, label):
        v = raw.get(key)
        if v is None or v == "":
            v = old.get(key, dflt)
        try:
            n = int(float(v))
        except Exception:
            errs.append("「%s」要填整数" % label)
            n = dflt
        if not (lo <= n <= hi):
            errs.append("「%s」要在 %d ~ %d 之间" % (label, lo, hi))
            n = dflt
        return n

    cfg["demote_seconds"] = _int_key("demote_seconds", 0, 600, 60, "抖动后降权多久")
    # Item 470：连续软失败的升级阈值 / 连续窗口
    cfg["soft_fail_streak"] = _int_key("soft_fail_streak", 1, 10, 3, "连续软失败几次升级")
    cfg["soft_streak_window"] = _int_key("soft_streak_window", 30, 6 * 3600, 600, "软失败连续窗口")
    cfg["inline_retry"] = _int_key("inline_retry", 0, INLINE_RETRY_MAX, 0, "抖动时原地重试次数")
    cfg["inline_retry_wait"] = _int_key("inline_retry_wait", 0, INLINE_RETRY_WAIT, 2,
                                       "原地重试间隔")
    cfg["chain_fuse"] = _int_key("chain_fuse", 0, 86400, 1800, "保险丝秒数")

    # ---- 每个成员的耐心值 ----
    # 页面填一个秒数（首字耐心）；config.json 里还能细分 {silent, plain_first, request}。
    # 慢模型（60 秒才开口）不单独给耐心，就会被全局 45 秒的静默超时判死，
    # 而「测试」按钮走非流式（90 秒）→ 于是"测试通过、真用就挂"。
    tm_out = {}
    tm_in = raw.get("timeout_by_member")
    if tm_in is None:
        tm_in = old.get("timeout_by_member") or {}
    if isinstance(tm_in, dict):
        live = {m for ms in (cfg.get("chains") or {}).values() for m in ms}
        for m, v in tm_in.items():
            m = str(m or "").strip()
            m = to_pid_member(m, nm_pid_now)
            if m not in live:
                warns.append("耐心值里的「%s」不在任何组里，已忽略" % m)
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                v = {"silent": v, "plain_first": v}
            if not isinstance(v, dict):
                errs.append("「%s」的耐心值要填秒数" % m)
                continue
            item = {}
            for f in ("silent", "plain_first", "request"):
                x = v.get(f)
                if x in (None, ""):
                    continue
                try:
                    n = int(float(x))
                except Exception:
                    errs.append("「%s」的 %s 耐心要填整数秒" % (m, f))
                    continue
                if not (1 <= n <= 900):
                    errs.append("「%s」的 %s 耐心要在 1 ~ 900 秒之间" % (m, f))
                    continue
                item[f] = n
            if item:
                tm_out[m] = item
    if tm_out:
        cfg["timeout_by_member"] = tm_out
    elif raw.get("timeout_by_member") is not None:
        # 页面主动清空了：别让磁盘上的旧值复活
        cfg.pop("timeout_by_member", None)

    # 风控词追加表：页面没有输入框，元数据里下发的就是磁盘上的值，
    # 页面保存时原样带回来，所以这两条路结果一致。别的脚本提交时如果
    # 整个字段都没带（None），沿用旧值——UI_KEYS 收窄不能把用户手写的词抹掉。
    rme = raw.get("risk_marks_extra")
    if rme is None:
        rme = old.get("risk_marks_extra")
    if isinstance(rme, (list, tuple)):
        words = [x.strip() for x in rme if isinstance(x, str) and x.strip()]
        # 空数组也写回去：用户清空是有效意图，别让它变成"继承默认"。
        # 但为了不把 config.json 撑脏，空表就不落盘了，读的时候当成没有。
        if words:
            cfg["risk_marks_extra"] = words

    # ---- 系统提示词注入（词表「嘱咐」）----
    # 组框有字完全顶替预设；组框空 + 预设开关开 = 用预设；组开关关 = 不发。
    def _inj_item(v, label):
        if not isinstance(v, dict):
            errs.append("%s 要写成 {on, text}" % label)
            return None
        t = v.get("text")
        t = t.strip() if isinstance(t, str) else ""
        if t and len(t) > INJECT_MAX:
            errs.append("%s 超长了（%d 字，最多 %d 字）。system 在超长裁剪时"
                        "一条不丢，太长会把对话历史挤掉" % (label, len(t), INJECT_MAX))
            return None
        # text 永远写出来（空串也写）：这样页面能区分"从没配过"（键不存在→显示
        # 默认文案）和"用户自己删空了"（text=""→显示空框）。不写空串的话，
        # 用户删光保存后一轮询默认文案又冒回来，等于删不掉。
        return {"on": bool(v.get("on")), "text": t}

    si = raw.get("system_inject")
    if si is None:
        si = old.get("system_inject")
    if isinstance(si, dict):
        item = _inj_item(si, "预设嘱咐")
        if item:
            cfg["system_inject"] = item
    elif si is not None:
        errs.append("system_inject 要写成 {on, text}")

    sib = raw.get("system_inject_by_chain")
    if sib is None:
        sib = old.get("system_inject_by_chain")
    if isinstance(sib, dict):
        live = cfg.get("chains") or {}
        sib_out = {}
        for g, v in sib.items():
            g = str(g or "").strip()
            if g not in live:
                if isinstance(v, dict) and (v.get("on") or (v.get("text") or "").strip()):
                    warns.append("组嘱咐里的「%s」已经不是路由组了，已忽略" % g)
                continue
            item = _inj_item(v, "组「%s」的嘱咐" % g)
            if item:
                # 暴露给下游：和组嘱咐存在同一处。默认 true=暴露；
                # 关掉的组不进 /v1/models，但按正确模型名照样能调用。
                # 只有提交方给了 expose 才写这个键：没给 = 按默认暴露读
                # （group_exposed 缺键就是 true），老保存形态一个字节都不变。
                if "expose" in v:
                    item["expose"] = bool(v.get("expose"))
                # 均衡负载同一模板：只有提交方给了 balance 才写这个键，
                # 没给 = 按默认不均衡读（group_balance 缺键就是 false）。
                if "balance" in v:
                    item["balance"] = bool(v.get("balance"))
                sib_out[g] = item
        if sib_out:
            cfg["system_inject_by_chain"] = sib_out
    elif sib is not None:
        errs.append("system_inject_by_chain 要写成 {组名: {on, text}}")

    return cfg, errs, warns


def file_version():
    """
    配置文件的内容指纹。页面保存时带上它，服务端一比对就知道
    "你编辑的这半小时里，别人（另一个窗口、或者你手改文件）动过没有"。
    """
    try:
        with open(CONFIG_PATH, "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()[:12]
    except Exception:
        return ""


BACKUP_DIR = os.path.join(RUNTIME_DIR, "backups")
BACKUP_KEEP = 10


def rotate_backup():
    """
    每次保存前留一份带时间戳的快照。
    只留一份 .bak 的话，连改两次坏配置就再也回不到好版本了——那才是真要命。
    """
    try:
        if not os.path.exists(CONFIG_PATH):
            return
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dst = os.path.join(BACKUP_DIR, "config-%s.json" % stamp)
        # 同一秒内保存两次时别互相覆盖
        i = 1
        while os.path.exists(dst):
            dst = os.path.join(BACKUP_DIR, "config-%s-%d.json" % (stamp, i))
            i += 1
        shutil.copyfile(CONFIG_PATH, dst)
        files = sorted(f for f in os.listdir(BACKUP_DIR)
                       if f.startswith("config-") and f.endswith(".json")
                       and os.path.isfile(os.path.join(BACKUP_DIR, f)))
        for f in files[:-BACKUP_KEEP]:
            try:
                os.remove(os.path.join(BACKUP_DIR, f))
            except Exception:
                pass
    except Exception:
        pass


def legacy_member_map(raw_doc, new_cfg):
    """升级到 pid 的旧成员串 → 新串。

    raw_doc 是【磁盘上的原始 JSON】（normalize 前，chains 还是名字前缀）——
    旧串从这里拿；new_cfg 是 normalize 后的配置（pid 已补齐、即将写盘）——
    pid 是 normalize 现场发的号，必须以它为准，别处再 normalize 会发新号对不上。
    """
    if not isinstance(raw_doc, dict) or not isinstance(new_cfg, dict):
        return {}
    nm_pid = pid_map(new_cfg)
    if not nm_pid:
        return {}
    out = {}
    for ms in (raw_doc.get("chains") or {}).values():
        if not isinstance(ms, list):
            continue
        for m in ms:
            if not isinstance(m, str) or "/" not in m:
                continue
            pre = m.split("/", 1)[0]
            if PID_RE.match(pre):
                continue            # 已经是 pid 前缀，不用搬
            p = nm_pid.get(pre)
            if p:
                out[m] = p + "/" + m.split("/", 1)[1]
    return out


def write_config(cfg):
    """
    原子写：唯一临时文件 → 自检 → 备份旧版 → 替换。

    以前用的是固定的 config.json.tmp：两个人同时保存时，一个刚 os.replace 走，
    另一个的句柄还指着那个路径，轻则 500，重则把半截内容落到正式文件上，
    而 .bak 是从这份坏文件复制的，等于连安全网一起坏掉。现在临时文件名每次唯一，
    整段流程上锁，替换前还要自己读回来解析一遍。
    """
    with SAVE_LOCK:
        data = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        json.loads(data)          # 序列化结果自己都读不回来就别写了
        # 有人喜欢把 config.json 做成软链（比如挂到同步盘）。os.replace 会
        # 把链接本身替换成普通文件，同步盘就脱钩了——写到链接的终点去。
        target = CONFIG_PATH
        if os.path.islink(CONFIG_PATH):
            target = os.path.realpath(CONFIG_PATH)
            log("config.json 是软链接，实际写入 %s" % target)
        folder = os.path.dirname(target) or "."
        fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            with open(tmp, "r", encoding="utf-8") as f:
                json.loads(f.read())      # 落盘之后再读一遍，磁盘满/编码错能在这里发现
            if os.path.exists(CONFIG_PATH):
                try:
                    _bak = os.path.join(RUNTIME_DIR, "config.json.bak")
                    shutil.copyfile(CONFIG_PATH, _bak)
                except Exception:
                    pass
                rotate_backup()
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass


def random_listen_key():
    return "sk-router-" + secrets.token_urlsafe(18)


def ensure_listen_key():
    """
    config.json 里从来没写过 listen_key 这个键，就生成一个随机口令替用户补上。
    写过（哪怕是空字符串）= 用户自己设过或主动清过，一个字都不动。
    返回 True 表示这次生成并写盘了。
    """
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return False
    if not isinstance(raw, dict) or "listen_key" in raw:
        return False
    raw["listen_key"] = random_listen_key()
    raw["listen_key_auto"] = True     # 页面据此标注「这串是程序生成的」
    try:
        write_config(raw)
    except Exception as e:
        log("自动生成接口口令没写成：%s" % e)
        return False
    reload_config(force=True)
    log("config.json 里没写 listen_key，已自动生成随机口令；客户端接入时带上它，"
        "在状态页「怎么接进客户端」里可以复制")
    return True


def load_config():
    """读配置；有语法错就把位置和那一行打出来，不要一崩了之。

    这里用 raw() 而不是 log()：多行指引是一整块，前面挂个时间戳反而看不清。
    启动阶段的这些话同时进网页「运行日志」页签。
    """
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except json.JSONDecodeError as e:
        raw("")
        raw("config.json 第 %d 行第 %d 列写错了：%s" % (e.lineno, e.colno, e.msg))
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                line = (f.readlines()[e.lineno - 1] or "").rstrip()
            raw("   这一行是：%s" % line)
            raw("   " + " " * (len("   这一行是：") - 2) + "^")
        except Exception:
            pass
        raw("")
        raw("常见原因：上一行结尾少了逗号、多了一个逗号、引号没配对、括号没闭合。")
        bak = os.path.join(RUNTIME_DIR, "config.json.bak")
        if os.path.exists(bak):
            try:
                with open(bak, "r", encoding="utf-8") as f:
                    json.load(f)
                raw("旁边有一份完好的备份 %s ——把它复制成 config.json 就能先跑起来。" % bak)
            except Exception:
                pass
        raw("改好再运行一次。")
        return None
    except FileNotFoundError:
        raw("找不到配置文件：%s" % CONFIG_PATH)
        return None
    except Exception as e:
        raw("config.json 读不了：%s" % e)
        return None
    cfg, bad = normalize(doc)
    if bad:
        raw("")
        raw("config.json 有几处写不对，程序没法正常跑：")
        for b in bad:
            raw("   · %s" % b)
        raw("")
        raw("（能自动纠正的已经改了；上面这些改好再运行。）")
        if not cfg.get("chains"):
            return None
    return cfg
