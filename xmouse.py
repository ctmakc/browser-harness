"""Настоящий системный курсор (X11 XTest) для human.py: курсор владельца на экране идёт тем же путём,
что и события мыши, которые получает страница. Только движение, без кликов (клик шлёт CDP в нужную вкладку).
Процесс живёт весь скрипт: читает со stdin строки «x y» в пикселях экрана и сразу ставит туда курсор.
«q» или конец ввода — выход. Запуск — только из human.py (/usr/bin/python3, в venv харнесса нет Xlib)."""
import os, sys
from Xlib import X, display
from Xlib.ext import xtest

d = display.Display(os.environ.get("BU_XDISPLAY", ":0"))
print("ready", flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line or line == "q":
        break
    if line == "pos":
        p = d.screen().root.query_pointer()
        print(p.root_x, p.root_y, flush=True)
        continue
    try:
        x, y = (int(float(v)) for v in line.split()[:2])
    except ValueError:
        continue
    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
    d.sync()
