"""Настоящий системный курсор (X11 XTest) для human.py: курсор владельца на экране идёт тем же путём,
что и события мыши, которые получает страница. Только движение, без кликов (клик шлёт CDP в нужную вкладку).
Процесс живёт весь скрипт: читает со stdin строки «x y» в пикселях экрана и сразу ставит туда курсор.
«q» или конец ввода — выход. Запуск — только из human.py (/usr/bin/python3, в venv харнесса нет Xlib)."""
import os, sys
from Xlib import X, display
from Xlib.ext import xtest

d = display.Display(os.environ.get("BU_XDISPLAY", ":0"))


def idle_ms():
    """Сколько мс владелец не трогал мышь и клавиатуру (XScreenSaver); сбой — 0, то есть «он за машиной»."""
    try:
        import ctypes
        x, xss = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXss.so.1")
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XDefaultRootWindow.restype = ctypes.c_ulong

        class Info(ctypes.Structure):
            _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                        ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("eventMask", ctypes.c_ulong)]
        xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(Info)
        dp = ctypes.c_void_p(x.XOpenDisplay(os.environ.get("BU_XDISPLAY", ":0").encode()))
        i = xss.XScreenSaverAllocInfo()
        xss.XScreenSaverQueryInfo(dp, ctypes.c_ulong(x.XDefaultRootWindow(dp)), i)
        v = int(i.contents.idle)
        x.XCloseDisplay(dp)
        return v
    except Exception:
        return 0


# 05.12: курсор, который ставили мы, и отказ, если владелец взял мышь (его курсор ушёл не туда, куда ставили мы)
last, gave_up = None, False
print("ready", flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line or line == "q":
        break
    if line == "pos":
        p = d.screen().root.query_pointer()
        print(p.root_x, p.root_y, flush=True)
        continue
    if line == "idle":
        print(idle_ms(), flush=True)
        continue
    if line == "state":
        print("user" if gave_up else "ok", flush=True)
        continue
    try:
        x, y = (int(float(v)) for v in line.split()[:2])
    except ValueError:
        continue
    if gave_up:
        continue
    if last is not None:
        p = d.screen().root.query_pointer()
        if abs(p.root_x - last[0]) > 3 or abs(p.root_y - last[1]) > 3:
            gave_up = True      # владелец двигает мышь — больше не трогаем его курсор до конца скрипта
            continue
    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
    d.sync()
    last = (x, y)
