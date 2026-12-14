"""state：全部跨模块全局态的单一定义点。可变容器（CONFIG/SPEED）只就地
更新不重绑定；需要重绑定的（ACTUAL_PORT）用 state.属性 显式引用。"""
import collections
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

# 项目根 = 入口文件所在目录（router/ 的上级）。config.json 留在根目录（用户能直接看到），
# 其余运行产物（calls/speed/concurrency/备份/日志）收进 runtime/，好让根目录只剩代码
APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNTIME_DIR = os.path.join(APP_ROOT, "runtime")
try:
    os.makedirs(RUNTIME_DIR, exist_ok=True)
except Exception:
    pass       # 只读盘/权限不足：各写入点在落盘时自己会兜错
CONFIG_PATH = os.path.join(APP_ROOT, "config.json")
CONFIG_GONE_WARNED = False


CONFIG = {}
LOG = []
LOG_LOCK = threading.Lock()
# ---- 进行中请求：请求「接单就亮」的临时实时记录，只存内存、重启清空。每请求一条，
# 由 do_POST 的 try/finally 开关，请求结束写进 LOG 时同步撤掉（同 id），完成行
# 原地替换进行中行，位置不跳。与 LOG_LOCK 永不嵌套；只碰下面这层锁。
LIVE = {}                    # rid -> record dict
LIVE_LOCK = threading.Lock()
LIVE_KEEP = 64              # 进行中并发上限，超出丢最旧（按登记先后）
LIVE_SYNC_MS = 250          # 流式热路径刷新 LIVE 的节流间隔
# 调用记录要落盘：「最近调用」翻页翻到两天前还看得见，自动测速也直接
# 从这些记录里读，不另外维护一份滑窗。存成 JSONL 追加写——
# 每次请求只追加一行，不用把 500 条整表重写一遍。
CALLS_PATH = os.path.join(RUNTIME_DIR, "calls.jsonl")
CALLS_KEEP = 1200           # 内存和界面上最多保留多少条：对齐文件轮转线，
                            # 界面能翻到文件里全部存下的记录，磁盘占用不变
CALLS_ROTATE = 1200         # 文件长到这个行数就压缩重写一次
CALLS_LOCK = threading.Lock()

# ---- 运行日志：终端窗口里滚出来的那些字在网页上的镜像。
# 只存内存、重启清空（终端关了就没了，它也一样）。每条带自增序号 RAW_SEQ，
# 页面按序号增量拉取，不用每次拖动 2000 行。
RAW_KEEP = 2000              # 满了丢最老的
# [(序号, "HH:MM:SS", 正文, 类别), ...] 旧的在前。类别：log=运行日志（网页前面挂时间戳）、
# raw=原样输出（横幅/多行报错，网页不挂时间戳，保持它自己的排版）
RAWS = collections.deque(maxlen=RAW_KEEP)
RAW_LOCK = threading.Lock()
RAW_SEQ = 0                  # 已分配的最大序号，0 表示一条都还没有

# ---- 成员快照：每个成员单独存最近 MEMBER_SNAP_KEEP 条**成功**记录，持久落盘，
# 不随全局 calls.jsonl 轮转被挤掉。长期不用的成员靠它找回自己的速度记忆。
# 只装真实流量（页面「测试/测一下」不进），口径同自动测速（成功、tok>0、ms>0）。
MEMBER_SNAP = {}             # 成员 -> [row, ...]，新的在前，最多 MEMBER_SNAP_KEEP 条
MEMBER_SNAP_KEEP = 50
MEMBER_SNAP_LOCK = threading.Lock()
MEMBERS_PATH = os.path.join(RUNTIME_DIR, "members.json")

# ---- 会话指纹：调用记录里「这条属于哪个会话」。
# 客户端每轮把整段对话历史重新发上来，所以同一会话的请求有稳定的内容特征。
# 这里登记「短号 -> 特征集合」，认出来的请求就是老会话，认不出来才发新号。
# 落盘是为了重启后老会话还能认出来（只在内存里的话，重启第一条请求就全变新会话）。
SESSION_TTL = 30 * 24 * 3600   # 登记超过 30 天没见就不再认（久了内容也会变）
SESSIONS_KEEP = 200            # 最多登记这么多个会话，满了淘汰最久没见的
SESSIONS = {}                  # 短号 -> {"head":[...],"tail":[...],"first":ts,"last":ts,"n":计数}
SESSIONS_LOCK = threading.Lock()
SESSIONS_PATH = os.path.join(RUNTIME_DIR, "sessions.json")
SLOTS = None
LIST_CACHE = {}      # (供应商, 地址, 密钥) -> (时间, [模型 id])，缓存 5 分钟
LIST_LOCK = threading.Lock()
STARTED = time.time()
ACTUAL_PORT = 18800     # 真正在监听的端口。改了 listen_port 但没重启时，这两个值会不一样
STATS = {"ok": 0, "fail": 0}   # 页面上的"本次启动一共跑了多少次"，重启清零
PINS = {}            # 组名 -> {"member": "供应商/模型", "until": 时间戳}；只影响新请求
PINS_LOCK = threading.Lock()
# 写 config.json 的整段流程要串行：两个线程各写各的临时文件再互相 os.replace，
# 会把正式文件写成"旧 JSON + 新 JSON 尾巴"。用 RLock 是因为 write_config 会被
# save_config / restore_backup 在已持锁的情况下再调一次。
SAVE_LOCK = threading.RLock()



# ---- 就地更新帮助函数：CONFIG/SPEED 必须保持同一个 dict 对象，
# from-import 拿到引用的模块才能看到更新（重绑定会让人拿旧值）
def set_config(new):
    CONFIG.clear()
    CONFIG.update(new)
    # STATS 不在这清：它是「本次启动一共跑了多少次，重启清零」的语义，
    # 热重载（页面保存/手改 config.json）不该把计数假归零（拆分时误带入，已纠）


# ---- 测速全局态：speed.json 是测量值不是配置；Handler（run_speed）也要
# 改 SPEED_BUSY，所以统一放全局态单点，speed.py 从这里 import
SPEED = {}
SPEED_LOCK = threading.Lock()
SPEED_GATE = threading.Lock()
SPEED_BUSY = False

# ---- 并发上限（自学值）：成员 → 同时最多几个请求。手填的写在 config.json 的
# concurrency_by_member 里，这里是「边用边学」学到的，单独存一个文件，不碰配置。
# 为什么分开：配置是「人定的」，学到的值是「刚才撞了」的临时结论，重启后
# 上游可能已经变了，混在一起会让人分不清哪条是自己写的。
CONCUR = {}
CONCUR_LOCK = threading.Lock()
CONCUR_PATH = os.path.join(RUNTIME_DIR, "concurrency.json")
# ---- 运行状态落盘：冷却/降权/置顶/会话亲和。存绝对时间戳，重启后按当前时间
# 判断还有效才恢复；脏标记由 health 的落盘线程消费，谁改了状态谁 set 一下。
RUNTIME_STATE_PATH = os.path.join(RUNTIME_DIR, "runtime_state.json")
RUNTIME_STATE_DIRTY = threading.Event()

# ---- 会话亲和表：会话内容 hash → 最近跑通的成员 + 时间戳。
# 随运行状态落盘（没到期的重启后读回来），TTL 到期自动清，防无限长大
AFFINITY = {}
AFFINITY_TTL = 600          # 秒。上游提示缓存一般几分钟到十几分钟，10 分钟够吃
AFFINITY_LOCK = threading.Lock()   # take/record/清理都要包锁：并发迭代 dict 会炸

# ---- 自动测速（真实请求采样）：读数直接从调用记录（LOG / calls.jsonl）里算，
# 不再单独维护一份滑动窗口——两份数据迟早会对不上。口径见 speed.auto_stats
SPEED_PROMPT = "Count from 1 to 20. Output only the numbers, separated by spaces."
SPEED_TOTAL_CAP = 90


def set_speed(d):
    SPEED.clear()
    SPEED.update(d)


class _Slots(object):
    """并发槽：信号量本身不可重绑（跨模块引用会失效），包一层可 reset 的壳"""

    def __init__(self, n=64):
        self._sem = threading.BoundedSemaphore(int(n))

    def reset(self, n):
        self._sem = threading.BoundedSemaphore(int(n))

    def acquire(self, timeout=None):
        return self._sem.acquire(timeout=timeout)

    def release(self):
        self._sem.release()


SLOTS = _Slots()

