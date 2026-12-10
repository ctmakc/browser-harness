"""Метка своего ввода: системные события X, которые шлёт сам харнесс (XTest: xmouse.py — курсор human.py,
xkeys.py — клавиши fill_saved_password), не считаются присутствием владельца.

09.12 22:26 и 22:46 агенты ICO-оплаты и TikTok Ads входили в Chrome владельца при простое 10 мин; их XTest-ввод
сбрасывал простой X (XScreenSaver idle считает любой ввод, и XTest тоже), через 2–5 с nightgate.owner_present()
видел «трогал мышь 0 с назад» и закрывал Chrome кодом 75 всей очереди — очередь стояла с 21:35.

Как считаем. Перед первым своим событием харнесс записывает в OWN_INPUT:
  owner_last — когда владелец последний раз трогал мышь/клавиатуру (сейчас − простой X, до нашего ввода);
  start/end  — окно нашего ввода (end продлевается при каждом событии).
owner_idle_ms(): последнее событие X (сейчас − простой) попало в окно [start, end + GRACE_S] — это наш ввод,
простой владельца считаем от owner_last. Событие позже окна — его рука: простой X как есть, замок кода 75 работает.
xmouse.py, увидев, что курсор ушёл не туда, куда ставили мы, пишет owner(): окно закрыто, owner_last = сейчас.

Подделать отсутствие владельца файлом нельзя дальше, чем на одно окно: окно в будущем, длиннее MAX_WINDOW_S
или с owner_last позже start не принимается. Модуль без зависимостей: его грузят и venv харнесса,
и /usr/bin/python3 -I (xmouse.py, xkeys.py)."""
import json
import os
import time
from pathlib import Path

OWN_INPUT = Path(os.environ.get("BH_OWN_INPUT_FILE") or
                 Path(os.environ.get("HOME", "/home/llm")) / ".local/state/browser-harness/own-input.json")
GRACE_S = float(os.environ.get("BH_OWN_INPUT_GRACE_S", "1.5"))   # от последнего своего события до сброса X
MAX_WINDOW_S = 3600                                                # окно дольше часа — не наше, не верим
_TICK_S = 0.25                                                     # как часто xmouse продлевает окно на диске


def x_idle_ms():
    """Простой X на экране :0 (XScreenSaver) — любой ввод, и наш XTest тоже. Нет доступа к X — None."""
    try:
        import ctypes
        x, xss = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXss.so.1")
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XDefaultRootWindow.restype = ctypes.c_ulong

        class Info(ctypes.Structure):
            _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                        ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("eventMask", ctypes.c_ulong)]
        xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(Info)
        if not os.environ.get("XAUTHORITY"):
            os.environ["XAUTHORITY"] = os.path.join(os.environ.get("HOME", "/home/llm"), ".Xauthority")
        raw = x.XOpenDisplay(os.environ.get("BU_XDISPLAY", ":0").encode())
        if not raw:
            return None
        dp = ctypes.c_void_p(raw)
        i = xss.XScreenSaverAllocInfo()
        xss.XScreenSaverQueryInfo(dp, ctypes.c_ulong(x.XDefaultRootWindow(dp)), i)
        v = int(i.contents.idle)
        x.XCloseDisplay(dp)
        return v
    except Exception:
        return None


def _load():
    try:
        s = json.loads(OWN_INPUT.read_text())
        return {k: float(s[k]) for k in ("owner_last", "start", "end")}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _merge(a, b):
    """Два окна (наше в памяти и с диска, где мог писать другой процесс): свежее знание о владельце главнее,
    конец окна — самый поздний."""
    if not b:
        return a
    if b["owner_last"] > a["owner_last"]:
        a, b = b, a
    start = min(a["start"], b["start"]) if a["owner_last"] == b["owner_last"] else a["start"]
    return {"owner_last": a["owner_last"], "start": start, "end": max(a["end"], b["end"])}


def _save(s, merge=True):
    """Записать окно (слить с тем, что на диске) и вернуть то, что записано."""
    try:
        if merge:
            d = _load()
            if d and _valid(d, time.time()):
                s = _merge(s, d)
        OWN_INPUT.parent.mkdir(parents=True, exist_ok=True)
        tmp = OWN_INPUT.with_name(f"{OWN_INPUT.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({**s, "pid": os.getpid()}))
        os.replace(tmp, OWN_INPUT)
    except OSError:
        pass
    return s


def _valid(s, now):
    return bool(s) and s["owner_last"] <= s["start"] <= s["end"] <= now + 1 and s["end"] - s["start"] <= MAX_WINDOW_S


def owner_last_input(x_idle, now=None, state=None):
    """Unix-время последнего ввода владельца: последнее событие X, если оно вне окна нашего ввода, иначе owner_last."""
    now = time.time() if now is None else now
    last = now - x_idle / 1000.0
    s = _load() if state is None else state
    if _valid(s, now) and s["start"] - 0.05 <= last <= s["end"] + GRACE_S:
        return s["owner_last"]
    return last


def owner_idle_ms(x_idle=None, now=None):
    """Простой владельца в мс без учёта ввода харнесса. Нет доступа к X — None."""
    now = time.time() if now is None else now
    x_idle = x_idle_ms() if x_idle is None else x_idle
    if x_idle is None:
        return None
    return max(0, int((now - owner_last_input(x_idle, now)) * 1000))


class Marker:
    """Окно своего ввода для процесса, который шлёт XTest: tick() перед каждым своим событием, flush() в конце.

    Окно [start, end] растёт, только пока X между нашими событиями никто другой не трогал: после паузы длиннее
    GRACE_S tick() сверяет простой X, и событие позже end + GRACE_S — рука владельца: owner_last = его время,
    окно начинается заново. Его ввод ближе GRACE_S к нашему событию неотличим от нашего (мышь ловит xmouse.py
    по уходу курсора и зовёт owner())."""

    def __init__(self, idle_fn=x_idle_ms, clock=time.time):
        self.idle_fn, self.clock, self.state, self._saved = idle_fn, clock, None, 0.0

    def tick(self):
        now = self.clock()
        s = self.state
        if s is None or now - s["end"] > GRACE_S:
            if s is None:
                s = _load()
            x_idle = self.idle_fn()
            if x_idle is None:
                last = now                                   # X не ответил — считаем, что он только что был
            else:
                last = now - x_idle / 1000.0
            if _valid(s, now) and s["start"] - 0.05 <= last <= s["end"] + GRACE_S:
                s = dict(s)                                  # X с прошлого нашего события трогали только мы
            else:
                s = {"owner_last": min(last, now), "start": now, "end": now}
            s["end"] = now
            self.state = _save(s)
            self._saved = now
            return self.state
        s["end"] = now
        if now - self._saved >= _TICK_S:
            self.state = _save(s)
            self._saved = now
        return self.state

    begin = tick

    def flush(self):
        if self.state is not None:
            self.state = _save(self.state)                   # end — время нашего последнего события

    def owner(self):
        """Владелец сам взял мышь: окно закрыто, его ввод — сейчас."""
        now = self.clock()
        self.state = None
        _save({"owner_last": now, "start": now, "end": now}, merge=False)
