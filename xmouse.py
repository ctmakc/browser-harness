"""Настоящий системный курсор (X11 XTest) для human.py: курсор владельца на экране идёт тем же путём,
что и события мыши, которые получает страница. Только движение, без кликов (клик шлёт CDP в нужную вкладку).
Процесс живёт весь скрипт: читает со stdin строки «x y» в пикселях экрана и сразу ставит туда курсор.
«q» или конец ввода — выход. Запуск — только из human.py (/usr/bin/python3, в venv харнесса нет Xlib)."""
import os, sys
from Xlib import X, display
from Xlib.ext import xtest

d = display.Display(os.environ.get("BU_XDISPLAY", ":0"))


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # -I не кладёт папку скрипта в путь
import owninput  # noqa: E402

# 09.12: каждое наше движение — в окно своего ввода (owninput.py), иначе nightgate принимал его за руку владельца
mark = owninput.Marker()


def idle_ms():
    """Сколько мс владелец не трогал мышь и клавиатуру — без нашего XTest; сбой — 0, то есть «он за машиной»."""
    v = owninput.owner_idle_ms()
    return 0 if v is None else v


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
            mark.owner()        # и это его ввод, ворота должны его видеть
            continue
    mark.tick()
    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
    d.sync()
    last = (x, y)
mark.flush()
