"""Số đo thật của máy và tiến trình trên Windows, chỉ dùng thư viện chuẩn. Hệ điều hành khác trả None (dashboard ghi "không đo được")."""
import ctypes
import sys
import threading
import time

WIN = sys.platform == "win32"
_lock, _prev, _last = threading.Lock(), None, None

if WIN:
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype, k32.OpenProcess.argtypes = wintypes.HANDLE, (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))

    class _Mem(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [(n, ctypes.c_uint64) for n in ("total", "avail", "page_total", "page_avail", "virt_total", "virt_avail", "ext")]

    class _Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in ("peak_rss", "rss", "qpp", "qp", "qnpp", "qnp", "pagefile", "peak_pagefile")]

    k32.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD)


def memory():
    """(tổng, còn trống) tính bằng byte."""
    if not WIN:
        return None
    m = _Mem()
    m.length = ctypes.sizeof(m)
    return (m.total, m.avail) if k32.GlobalMemoryStatusEx(ctypes.byref(m)) else None


def cpu():
    """% CPU cả máy giữa hai lần gọi cách nhau ít nhất 0,5 giây. Lần gọi đầu trả None."""
    global _prev, _last
    if not WIN:
        return None
    with _lock:
        if _prev and time.time() - _prev[0] < .5:
            return _last
        t = [wintypes.FILETIME() for _ in range(3)]
        if not k32.GetSystemTimes(*map(ctypes.byref, t)):
            return None
        idle, kernel, user = ((x.dwHighDateTime << 32) | x.dwLowDateTime for x in t)      # kernel đã gồm idle
        now, old = (time.time(), idle, kernel + user), _prev
        _prev = now
        if old and now[2] > old[2]:
            _last = round(100 * (1 - (now[1] - old[1]) / (now[2] - old[2])), 1)
        return _last


def _open(pid):
    return k32.OpenProcess(0x1000, False, int(pid)) if WIN and pid else None       # PROCESS_QUERY_LIMITED_INFORMATION


def alive(pid):
    h = _open(pid)
    if not h:
        return False
    code = wintypes.DWORD()
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259       # STILL_ACTIVE
    k32.CloseHandle(h)
    return bool(ok)


def rss(pid):
    """Bộ nhớ đang dùng của một tiến trình, byte."""
    h = _open(pid)
    if not h:
        return None
    c = _Counters()
    c.cb = ctypes.sizeof(c)
    ok = k32.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb)
    k32.CloseHandle(h)
    return c.rss if ok else None
