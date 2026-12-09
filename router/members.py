"""members：成员快照——每个成员单独存最近 MEMBER_SNAP_KEEP（50）条成功调用记录。

为什么要单独存一份：全局调用记录（calls.jsonl）是有上限的流水账，高频成员的新
流量会把低频成员的老行挤出去。长期不用的成员一旦行被轮转掉，自动测速就样本不足、
页面徽标消失，它「自己以前多快」的记忆就断了。这份快照按成员分抽屉持久保存，
不随全局轮转被挤掉。

只装真实流量（页面「测试/测一下」不进），口径同自动测速 auto_stats：
成功、tok>0、ms>0。快照里的每条记录带全局同一个 id，界面按 id 去重后与全局
记录合并成「完整历史」。"""
import atexit
import json
import os
import tempfile
import threading
import time

from .state import *

_ID_LOCK = threading.Lock()
_ID_COUNTER = [0]


def new_id():
    """给一条调用记录发身份证号：毫秒时间戳 + 进程内计数，同毫秒多条也不会撞。
    快照和全局 calls.jsonl 用同一个 id，合并去重时按它对。"""
    with _ID_LOCK:
        _ID_COUNTER[0] += 1
        n = _ID_COUNTER[0]
    return "%d-%d" % (int(time.time() * 1000), n)


def _fingerprint(row):
    """老记录没有 id 时的去重指纹：成员+秒级 ts+耗时+提问摘要。
    同秒同成员同耗时同提问的两条会被当成一条——极罕见，可接受。"""
    return "%s|%s|%s|%s" % (row.get("member") or "", row.get("ts") or "",
                            row.get("ms") or "", (row.get("ask") or "")[:40])


def row_id(row):
    """取一条记录的去重钥匙：有 id 用 id，没有就回落指纹。"""
    i = row.get("id")
    return ("id:" + str(i)) if i else ("fp:" + _fingerprint(row))


def snap_qualifies(row):
    """这条记录该不该进成员快照（口径同 auto_stats）。
    - 真实流量：页面的「测试/测一下」ask 是「（页面测试）」，不进；
    - 成功、tok>0、ms>0：只认真正跑完整的一轮。"""
    if not isinstance(row, dict):
        return False
    if str(row.get("ask") or "") == "（页面测试）":
        return False
    if not row.get("member"):
        return False
    ok = row.get("ok")
    if ok is None:
        ok = str(row.get("result") or "").startswith("成功")
    if not ok:
        return False
    tok, ms = row.get("tok"), row.get("ms")
    if isinstance(tok, bool) or not isinstance(tok, (int, float)) or tok <= 0:
        return False
    if isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0:
        return False
    return True


def load_members():
    """启动读回快照。坏文件当空的——快照是附属品，不能拦住服务启动。
    顺手清掉已删除成员的幽灵抽屉（和 speed.json 一个口径：只留 live 名单）。"""
    try:
        with open(MEMBERS_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        from .core import log
        log("members.json 读不出来（%s），成员快照清空" % e)
        with MEMBER_SNAP_LOCK:
            MEMBER_SNAP.clear()
        return
    if not isinstance(d, dict):
        return
    with MEMBER_SNAP_LOCK:
        MEMBER_SNAP.clear()
        for k, v in d.items():
            if not isinstance(k, str) or "/" not in k or not isinstance(v, list):
                continue
            rows = [r for r in v if isinstance(r, dict)][:MEMBER_SNAP_KEEP]
            if rows:
                MEMBER_SNAP[k] = rows


def backfill_from_calls(rows):
    """启动时拿全局调用记录给快照补漏：按 id 合并，只补快照里没有的行。

    两个场景共用这一条路：
      · 首次升级：快照是空的，等于给每个成员各抽最近 50 条成功记录；
      · 上次进程在节流窗口里被强杀：磁盘快照可能少最后几条，但 calls.jsonl
        是逐条同步落的，这里能把它们补回来。
    已有快照的行一律保留（快照里可能有比全局更老的行，那正是它的价值）。
    返回补了多少行。"""
    added = 0
    with MEMBER_SNAP_LOCK:
        for m, lst in list(MEMBER_SNAP.items()):
            MEMBER_SNAP[m] = [dict(r) for r in lst]
        for r in rows:                   # LOG 新的在前
            m = r.get("member")
            if not m or not snap_qualifies(r):
                continue
            lst = MEMBER_SNAP.setdefault(m, [])
            key = row_id(r)
            if any(row_id(x) == key for x in lst):
                continue
            lst.append(dict(r))
            added += 1
        for m, lst in MEMBER_SNAP.items():
            lst.sort(key=lambda x: (x.get("ts") or 0, str(x.get("id") or "")), reverse=True)
            del lst[MEMBER_SNAP_KEEP:]
    if added:
        _save_members()
    return added


def record_snapshot(row):
    """把一条合格的调用记进该成员的快照（新的在前，最多 MEMBER_SNAP_KEEP 条）。
    写盘走 2 秒节流：高频路由下不每次请求都 dump 整个文件。"""
    if not snap_qualifies(row):
        return
    m = row["member"]
    # calls.jsonl 的行 member 是显示名（落盘口径）；快照键必须跟 live 名单一致
    # （pid 串），不然 load_members 的"只留 live"过滤会把整份快照当幽灵清掉。
    from .config import to_pid_member
    from .core import pid_map
    m = to_pid_member(m, pid_map()) or m
    with MEMBER_SNAP_LOCK:
        lst = MEMBER_SNAP.setdefault(m, [])
        lst.insert(0, dict(row))
        del lst[MEMBER_SNAP_KEEP:]
    _save_throttled()


_LAST_SAVE = [0.0]
_DIRTY = [False]
_TIMER = [None]


def _save_throttled():
    """两秒内的连发请求只写一次盘，但**不能直接丢掉**：节流窗口内先记脏，
    到点补写一次。否则进程在窗口里被重启，最后几条快照就白记了。"""
    _DIRTY[0] = True
    if time.time() - _LAST_SAVE[0] >= 2.0 and _TIMER[0] is None:
        _flush_snapshot()
        return
    if _TIMER[0] is not None:
        return
    t = threading.Timer(2.0, _flush_snapshot)
    t.daemon = True
    _TIMER[0] = t
    t.start()


def _flush_snapshot():
    if _TIMER[0] is not None:
        _TIMER[0].cancel()
        _TIMER[0] = None
    if not _DIRTY[0]:
        return
    _DIRTY[0] = False
    _LAST_SAVE[0] = time.time()
    _save_members()


import atexit
atexit.register(_flush_snapshot)    # 优雅退出时把节流窗口里攒的那条补上


def _save_members():
    """原子写 members.json。写失败绝不影响正常请求。"""
    with MEMBER_SNAP_LOCK:
        data = json.dumps(MEMBER_SNAP, ensure_ascii=False, indent=1) + "\n"
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(prefix=".members-", suffix=".tmp",
                                   dir=os.path.dirname(MEMBERS_PATH) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        json.loads(data)
        os.replace(tmp, MEMBERS_PATH)
        tmp = None
    except Exception as e:
        from .core import log
        log("成员快照没存下来（不影响使用）：%s" % e)
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass


def snapshot_rows(member):
    """取某成员的快照（副本，新的在前）。自动测速回落时用。"""
    with MEMBER_SNAP_LOCK:
        return [dict(r) for r in MEMBER_SNAP.get(member) or []]


def migrate_member_snap_keys(old_cfg, new_cfg, mapping=None):
    """把快照的旧键搬到新键。

    mapping 给定时（升级迁移：名字/模型 → pid/模型）按它精确搬，搬完不留旧键；
    没给时退回老规则：按「模型名相同、前缀不同、恰好一对一」猜。
    """
    new_live = {m for ms in ((new_cfg or {}).get("chains") or {}).values() for m in ms}
    with MEMBER_SNAP_LOCK:
        stale = [m for m in list(MEMBER_SNAP.keys()) if m not in new_live]
        moved = []
        if mapping:
            for old in stale:
                nm = mapping.get(old)
                if nm and nm in new_live and nm not in MEMBER_SNAP:
                    MEMBER_SNAP[nm] = MEMBER_SNAP.pop(old)
                    moved.append("%s → %s" % (old, nm))
                else:
                    MEMBER_SNAP.pop(old, None)
        else:
            for old in stale:
                if "/" not in old:
                    MEMBER_SNAP.pop(old, None)
                    continue
                model = old.split("/", 1)[1]
                cands = [m for m in new_live
                         if m.split("/", 1)[-1] == model and m not in MEMBER_SNAP]
                if len(cands) == 1:
                    MEMBER_SNAP[cands[0]] = MEMBER_SNAP.pop(old)
                    moved.append("%s → %s" % (old, cands[0]))
                else:
                    MEMBER_SNAP.pop(old, None)
    if moved:
        # core 导入本模块时 log 还没定义，只能到调用时再取
        from .core import log
        log("成员快照跟着搬家了：%s" % "；".join(moved))
        _save_members()


def member_history(member, global_rows, page=1, size=50):
    """某成员的「完整历史」= 全局调用记录里属于它的行 ∪ 它的快照，按 id
    （老行回落指纹）去重，时间倒序分页。

    返回 {rows, total, page, size}，rows 是当前页（新的在前）。
    去重时同一 id 优先用全局那条（字段更全，如 attempts 明细）。

    member 可能是 pid 串（页面 data-member）也可能是显示名（旧链接）；
    快照键跟 live 名单走（pid 串），全局记录的 member 是显示名（落盘口径）——
    两个都翻出来对，认出哪个就用哪个。"""
    from .config import to_pid_member
    from .core import pid_map, display_member
    m_pid = to_pid_member(member, pid_map()) or member
    m_disp = display_member(m_pid)
    by_key = {}
    # 先放快照，再用全局记录覆盖同 id 的那条（全局字段更全）
    for r in snapshot_rows(m_pid):
        by_key[row_id(r)] = r
    for r in global_rows:
        rm = r.get("member") or ""
        if rm != m_pid and rm != m_disp:
            continue
        by_key[row_id(r)] = r
    rows = list(by_key.values())
    # 时间倒序：ts 大的在前；ts 相同用 id 里的毫秒+计数做稳定排序（新的在前）
    rows.sort(key=lambda r: (int(r.get("ts") or 0), str(r.get("id") or "")), reverse=True)
    total = len(rows)
    try:
        page = max(1, int(page))
    except Exception:
        page = 1
    try:
        size = int(size)
    except Exception:
        size = 50
    size = max(1, min(size, 500))
    start = (page - 1) * size
    return {"rows": rows[start:start + size], "total": total,
            "page": page, "size": size}
