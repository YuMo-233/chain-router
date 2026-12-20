"""rawlog：上游原始回复的抓取与存储（Item 517「原始回复查看」）。

上游回复交还客户端之前，网关会做一轮处理：MarkupFilter 把正文里的工具标记
修成真 tool_calls、DSML 残片删掉、思考字段规范化、注入块剥除……处理完就再也
看不出「上游到底发了什么」。排查问题（尤其工具标记、思考混正文这类）时需要的
恰恰是处理前的原始形态。本模块把它单独存一份，按调用 id 取回给页面弹层展示。

为什么单独存、不塞 calls.jsonl：
- calls.jsonl 是有上限的流水账（CALLS_ROTATE 行轮转），原始回复动辄几百 KB 到
  几 MB，塞进去会撑爆账本，也拖累测速/翻旧账的读取；
- 所以按调用 id 一文件（runtime/raw/<id>.json），与 calls.jsonl 解耦：
  · 单份容量上限 RAW_MAX_BYTES，超了截断并如实记 dropped；
  · 文件总数上限 RAW_KEEP 份，超了按修改时间淘汰最旧的；
- 抓取/落盘/读取全程吞错：原始回复是附属品，磁盘再坏也不影响请求本身。
"""
import json
import os
import threading
import time

from .state import RUNTIME_DIR

RAW_DIR = os.path.join(RUNTIME_DIR, "raw")
RAW_KEEP = 200                    # 最多存这么多份原始回复，多了淘汰最旧的
RAW_MAX_BYTES = 4 * 1024 * 1024   # 单份上限 4 MiB：超了截断并记 dropped，不硬撑

_LOCK = threading.Lock()
_ALLOWED = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


def _safe_id(call_id):
    """调用 id 只允许安全字符（id 本来就是「毫秒时间戳-序号」）：
    拼文件名前必须过这一道，别让人拿参数往 runtime 外面写。"""
    if not call_id or not isinstance(call_id, str) or len(call_id) > 64:
        return None
    if call_id.startswith(".") or ".." in call_id:
        return None
    if any(ch not in _ALLOWED for ch in call_id):
        return None
    return call_id


def _dec(data):
    if isinstance(data, (bytes, bytearray)):
        return bytes(data).decode("utf-8", "replace")
    return data if isinstance(data, str) else str(data)


class RawCapture:
    """一次请求的原始回复收集器：非流式攒整包，流式逐行攒。

    总量按 max_bytes 封顶；超了停止追加并把差额记进 dropped，
    view() 里如实带 truncated/dropped，页面会明说「没存全」，不假装完整。
    """

    def __init__(self, max_bytes=RAW_MAX_BYTES):
        self.segments = []            # [{"kind": plain|stream, "member": 名, "text": 原文}]
        self.max_bytes = max(int(max_bytes or 0), 0)
        self.size = 0                 # 已存文本的字节数
        self.dropped = 0              # 因上限没存进去的字节数

    def has_content(self):
        return bool(self.segments)

    def add_plain(self, member, data):
        """非流式：上游整包响应，一个字节都不动地收进来。"""
        text = _dec(data)
        room = self.max_bytes - self.size
        b = text.encode("utf-8", "ignore")
        if len(b) <= room:
            self.size += len(b)
            self.segments.append({"kind": "plain", "member": member or "", "text": text})
            return
        cut = b[:max(room, 0)].decode("utf-8", "ignore")
        self.size += max(room, 0)
        self.dropped += len(b) - len(cut.encode("utf-8", "ignore"))
        if cut:
            self.segments.append({"kind": "plain", "member": member or "", "text": cut})

    def add_stream_line(self, member, line):
        """流式：上游发来的每一行原样收进来（含注释行/空行，那就是原始流的一部分）。

        同一成员连续的帧并进同一段；换成员（断流接手/换人重试）另起一段，
        段头带着成员名，页面能看出哪段是谁发的。"""
        if not line:
            return
        text = _dec(line).rstrip("\r\n")
        last = self.segments[-1] if self.segments else None
        same = (last is not None and last["kind"] == "stream"
                and (last.get("member") or "") == (member or ""))
        if not text and not same:
            return                    # 空行不开新段；有进行中的流式段才跟进去
        add = ("\n" if same and last["text"] else "") + text
        room = self.max_bytes - self.size
        b = add.encode("utf-8", "ignore")
        if len(b) <= room:
            self.size += len(b)
            if same:
                last["text"] += add
            else:
                self.segments.append({"kind": "stream", "member": member or "", "text": add})
            return
        cut = b[:max(room, 0)].decode("utf-8", "ignore")
        self.size += max(room, 0)
        self.dropped += len(b) - len(cut.encode("utf-8", "ignore"))
        if not cut:
            return
        if same:
            last["text"] += ("\n" if last["text"] else "") + cut
        else:
            self.segments.append({"kind": "stream", "member": member or "", "text": cut})

    def view(self):
        return {"segments": [dict(s) for s in self.segments],
                "dropped": self.dropped, "truncated": self.dropped > 0}


def _prune():
    """文件数超上限就淘汰最旧的（按修改时间，同刻按文件名兜底）。写失败不管。"""
    try:
        names = [n for n in os.listdir(RAW_DIR) if n.endswith(".json")]
        if len(names) <= RAW_KEEP:
            return
        rows = []
        for n in names:
            try:
                rows.append((os.path.getmtime(os.path.join(RAW_DIR, n)), n))
            except OSError:
                continue
        rows.sort()
        for _, n in rows[:len(rows) - RAW_KEEP]:
            try:
                os.remove(os.path.join(RAW_DIR, n))
            except OSError:
                pass
    except Exception:
        pass


def save(call_id, meta, capture):
    """把一份原始回复按调用 id 落盘。写失败只回 False，绝不向上抛——
    抓原始回复是附属品，不能因为它把请求链路带崩。"""
    cid = _safe_id(call_id)
    if cid is None or capture is None or not capture.has_content():
        return False
    doc = {"id": cid, "saved_at": int(time.time())}
    for k in ("time", "group", "member", "result", "ok"):
        v = (meta or {}).get(k)
        if v is not None:
            doc[k] = v
    view = capture.view()
    doc["size"] = capture.size
    doc["segments"] = view["segments"]
    doc["truncated"] = view["truncated"]
    doc["dropped"] = view["dropped"]
    tmp = None
    try:
        os.makedirs(RAW_DIR, exist_ok=True)
        path = os.path.join(RAW_DIR, cid + ".json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
        tmp = None
        with _LOCK:
            _prune()
        return True
    except Exception:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


def load(call_id):
    """按 id 取回一份原始回复。成功回 (doc, None)，失败回 (None, 一句人话)。

    端点拿失败原因直接回给页面：读不到要说清楚是「没存过」还是「存坏了」，
    别甩一句 500 让人猜。"""
    cid = _safe_id(call_id)
    if cid is None:
        return None, "id 不合法"
    path = os.path.join(RAW_DIR, cid + ".json")
    if not os.path.exists(path):
        return None, "这条调用没有存原始回复（功能上线前的旧记录，或已被容量上限挤掉）"
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            raise ValueError("not a dict")
        return doc, None
    except Exception:
        return None, "原始回复文件读坏了，看不到这份"

