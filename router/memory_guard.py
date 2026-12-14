"""系统内存压力闸门。

网关在极端内存压力下的第一原则是活着：让新请求先在门外等，
不要让它和正在跑的流一起挤进分配失败。这里只做最便宜的
「现在适不适合再开一单」判断，不管理已有请求。
"""
import ctypes
import os


# 一条最大请求体 8 MB，解析和上游转发时还会临时翻倍到几十 MB。
# 留 256 MB 物理余量是「新请求别再加压」的下限；512 MB 提交余量
# 是 Windows 分配失败前的保命线。等待只影响排队入口，不掐正在跑的流。
MIN_AVAILABLE_PHYSICAL = 256 * 1024 * 1024
MIN_AVAILABLE_COMMIT = 512 * 1024 * 1024


def _memory_status():
    """返回 (可用物理字节, 可用提交字节)；平台不支持时返回 None。"""
    if os.name != "nt":
        return None
    class Status(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("memory_load", ctypes.c_ulong),
            ("total_phys", ctypes.c_ulonglong),
            ("available_phys", ctypes.c_ulonglong),
            ("total_page_file", ctypes.c_ulonglong),
            ("available_page_file", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("available_virtual", ctypes.c_ulonglong),
            ("available_extended_virtual", ctypes.c_ulonglong),
        ]

    value = Status()
    value.length = ctypes.sizeof(Status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(value)):
        return None
    return value.available_phys, value.available_page_file


def memory_pressure():
    """True = 系统余量低，新请求先等。查询失败时放行，由 MemoryError 兜底。"""
    try:
        status = _memory_status()
        if status is None:
            return False
        available_physical, available_commit = status
        return (available_physical < MIN_AVAILABLE_PHYSICAL
                or available_commit < MIN_AVAILABLE_COMMIT)
    except Exception:
        return False
