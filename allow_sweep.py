#!/usr/bin/python3
"""Уборка осиротевших окон «Разрешить удалённую отладку?» в Chrome владельца (30.11.2026).

Что было: каждое WS-подключение к Chrome владельца (:9222, удалённая отладка включена в chrome://inspect)
ставит в Chrome окно «Разрешить». Демон, умерший до ответа (таймер погасил, BU_ALLOW_WAIT истёк, kill),
своё окно не снимает: Chrome держит его и после закрытия сокета (проверено на Chrome 153, отдельный
профиль на Xvfb, tests/allow_orphan_e2e.sh). За ночи 27–29.11 так накопилось 73 окна; «Разрешить» из
Telegram закрывало одно, на его месте вставало следующее. Отозвать запрос по протоколу нельзя, поэтому
окно закрываем кнопкой «Отмена» (левее «Разрешить» на 117 px, нажатие XTEST, как в chrome-allow).

Правило безопасности: «Отмену» жмём, только когда к этому Chrome никто не ждёт ответа. Порядок окон
в очереди Chrome не FIFO (опыт 30.11: две сироты + живой — вторая «Отмена» ушла живому, он получил 403),
поэтому при любом ждущем клиенте (живой демон с записью ожидания или неизвестный TCP-клиент порта)
не жмём ничего. Подключённые демоны харнесса (их сокет отвечает) в счёт не идут.

Механизм:
  * демон перед рукопожатием под flock пишет запись ожидания allow-wait-<name>.json (pid + время старта),
    после рукопожатия стирает; умирает в ожидании — сам зовёт `sweep` (finally в daemon.py);
  * убит без finally (SIGKILL) → запись остаётся «надгробием»: следующий демон и ворота обёртки
    (admin.py allow-gate) сначала убирают очередь (`before-connect`), а если убрать нельзя
    (экран заблокирован, есть ждущий клиент) — новое подключение не делают, код 75.

Окна Chrome поднимаются (смена фокуса) только если владелец не трогал мышь и клавиатуру
BH_ALLOW_SWEEP_IDLE секунд (120); иначе смотрим только видимое.

  allow_sweep.py sweep [--port 9222] [--name default] [--exclude-pid N] [--raise]
  allow_sweep.py before-connect --name default --ws ws://127.0.0.1:9222/...
  allow_sweep.py status
Журнал ~/.local/state/browser-harness/allow-sweep.log. Тест — BH_ALLOW_DISPLAY=:NN (свой Xvfb),
без него уборка трогает только Chrome владельца (:9222) на его дисплее.
"""
import fcntl
import json
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

STATE = Path(os.path.expanduser(os.environ.get("BH_STATE_DIR", "~/.local/state/browser-harness")))
LOG = STATE / "allow-sweep.log"
LOCK = STATE / "allow-sweep.lock"
OWNER_PORT = 9222
CANCEL_DX = int(os.environ.get("BH_ALLOW_CANCEL_DX", "117"))
MAX_CLICKS = int(os.environ.get("BH_ALLOW_SWEEP_MAX", "300"))
IDLE_RAISE = float(os.environ.get("BH_ALLOW_SWEEP_IDLE", "120"))


def _chrome_allow_dir():
    d = os.environ.get("BH_ALLOW_LIB")
    if d:
        return d
    return os.path.dirname(os.path.realpath(os.path.expanduser("~/.local/bin/chrome-allow")))


def _import_chrome_allow():
    """chrome_allow (поиск кнопки по картинке, нажатие XTEST). Его mss/numpy/Xlib стоят в пользовательском
    site-packages, а обёртка и демон зовут нас через `python3 -I` (без него) — добавляем путь сами."""
    import site
    for p in (_chrome_allow_dir(), site.getusersitepackages()):
        if p not in sys.path:
            sys.path.append(p)
    import chrome_allow
    return chrome_allow


def log(msg):
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(f"{time.strftime('%F %T')} [{os.getpid()}] {msg}\n")


@contextmanager
def locked(wait=60.0):
    """Один уборщик за раз; демон пишет запись ожидания под этим же замком (гонка «убираем — а тут новый»)."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w") as lk:
        deadline = time.time() + wait
        while True:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() > deadline:
                    raise TimeoutError("allow-sweep lock busy")
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


# ---------- записи ожидания ----------

def _wait_path(name):
    return STATE / f"allow-wait-{name}.json"


def _pid_start(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _alive(rec):
    return bool(rec) and rec.get("start") is not None and _pid_start(rec.get("pid")) == rec.get("start")


def read_wait(name):
    try:
        return json.loads(_wait_path(name).read_text())
    except (OSError, ValueError):
        return None


def all_waits():
    out = []
    for p in STATE.glob("allow-wait-*.json"):
        try:
            out.append(json.loads(p.read_text()))
        except (OSError, ValueError):
            pass
    return out


def write_wait(name, pid, ws):
    STATE.mkdir(parents=True, exist_ok=True)
    rec = {"name": name, "pid": pid, "start": _pid_start(pid), "ws": ws, "port": port_of(ws),
           "since": time.strftime("%F %T")}
    tmp = _wait_path(name).with_suffix(".tmp")
    tmp.write_text(json.dumps(rec))
    tmp.replace(_wait_path(name))
    return rec


def clear_wait(name, pid=None):
    rec = read_wait(name)
    if rec and (pid is None or rec.get("pid") == pid):
        try:
            _wait_path(name).unlink()
        except FileNotFoundError:
            pass


def owner_ws():
    """Адрес Chrome владельца, как его возьмёт демон: BU_CDP_WS или DevToolsActivePort профиля."""
    if os.environ.get("BU_CDP_WS"):
        return os.environ["BU_CDP_WS"]
    try:
        port, path = Path(os.path.expanduser("~/.config/google-chrome/DevToolsActivePort")).read_text().strip().split("\n", 1)
        return f"ws://127.0.0.1:{port.strip()}{path.strip()}"
    except (OSError, ValueError):
        return ""


def port_of(ws):
    m = re.match(r"wss?://[^/:]+:(\d+)", ws or "")
    return int(m.group(1)) if m else None


# ---------- кто ждёт ответа Chrome ----------

def _connected_daemon_pids():
    """PID демонов харнесса, у которых сокет отвечает (рукопожатие прошло, их окна в очереди нет)."""
    out = set()
    for pf in Path("/tmp").glob("bu-*.pid"):
        try:
            pid = int(pf.read_text().strip())
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(1)
            s.connect(str(pf.with_suffix(".sock")))
            s.close()
            out.add(pid)
        except (OSError, ValueError):
            pass
    return out


def _tcp_clients(port):
    """PID процессов с установленным TCP-подключением к 127.0.0.1:port (клиентская сторона)."""
    r = subprocess.run(["ss", "-tnpH", "state", "established", f"( dport = :{port} )"],
                       capture_output=True, text=True, timeout=10)
    pids = set()
    for line in r.stdout.splitlines():
        for m in re.finditer(r"pid=(\d+)", line):
            pids.add(int(m.group(1)))
    return pids


def waiting_clients(port, exclude=()):
    """Кто может ждать ответа на окно «Разрешить» у этого Chrome: живые записи ожидания + TCP-клиенты
    порта, кроме подключённых демонов харнесса. Две выборки через 0,3 с — короткие HTTP-запросы
    (/json/version) не в счёт. Пусто → все окна в очереди сироты."""
    excl = set(exclude) | {os.getpid()}
    live = {f"wait:{w.get('name')}:{w['pid']}" for w in all_waits()
            if w.get("port") == port and w.get("pid") not in excl and _alive(w)}
    conn = _connected_daemon_pids()
    a = _tcp_clients(port) - conn - excl
    if a:
        time.sleep(0.3)
        a &= _tcp_clients(port) - conn - excl
    return sorted(live | {f"tcp:{p}:{_comm(p)}" for p in a})


def _comm(pid):
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return "?"


# ---------- экран ----------

def _display(port):
    """Дисплей, на котором искать окно этого Chrome, или (None, причина)."""
    if os.environ.get("BH_ALLOW_DISPLAY"):
        return os.environ["BH_ALLOW_DISPLAY"], None
    if port != OWNER_PORT:
        return None, f"порт {port} не Chrome владельца, а свой дисплей не задан (BH_ALLOW_DISPLAY)"
    d = _import_chrome_allow().owner_display()
    return (d, None) if d else (None, "экран владельца заблокирован — окна не видно")


class Screen:
    def __init__(self, disp):
        os.environ["DISPLAY"] = disp
        ca = _import_chrome_allow()
        from Xlib import display
        self.ca, self.d = ca, display.Display(disp)

    def idle(self):
        try:
            return self.d.screen().root.screensaver_query_info().idle / 1000.0
        except Exception:
            return 0.0

    def _grab(self, left, top, w, h):
        import mss
        import numpy as np
        with mss.mss() as m:
            shot = m.grab({"left": int(left), "top": int(top), "width": int(w), "height": int(h)})
        rgb = np.frombuffer(shot.rgb, dtype=np.uint8).reshape(shot.height, shot.width, 3)
        return (rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)).astype(np.float32)

    def _match(self, img, left, top):
        """Центр кнопки «Разрешить» в куске экрана (те же пороги, что у chrome-allow) или None."""
        import numpy as np
        tpl = self.tpl
        th, tw = tpl.shape
        if img.shape[0] < th or img.shape[1] < tw:
            return None
        try:
            import cv2
            res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
            _, ncc, _, (px, py) = cv2.minMaxLoc(res)
        except ImportError:   # без OpenCV — медленный поиск chrome-allow
            hit = self.ca.locate(left, top, img.shape[1], img.shape[0])
            return (hit[0], hit[1]) if hit else None
        diff = float(np.abs(img[py:py + th, px:px + tw] - tpl).mean())
        if ncc < self.ca.MIN_NCC or diff > self.ca.MAX_DIFF:
            return None
        return int(left + px + tw // 2), int(top + py + th // 2)

    def find(self, raise_windows):
        """(x, y) кнопки «Разрешить» или None. Следующее окно очереди встаёт на место прежнего — сначала
        смотрим туда (доли секунды); иначе весь экран (OpenCV); не нашли и можно поднимать окна — chrome-allow."""
        if not hasattr(self, "tpl"):
            from PIL import Image
            import numpy as np
            self.tpl = np.asarray(Image.open(self.ca.TEMPLATE).convert("L"), dtype=np.float32)
            self.last = None
        th, tw = self.tpl.shape
        if self.last:
            x0, y0 = max(0, self.last[0] - tw // 2 - 8), max(0, self.last[1] - th // 2 - 8)
            hit = self._match(self._grab(x0, y0, tw + 16, th + 16), x0, y0)
            if hit:
                self.last = hit
                return hit
        r = self.d.screen()
        hit = self._match(self._grab(0, 0, r.width_in_pixels, r.height_in_pixels), 0, 0)
        if not hit and raise_windows:
            try:
                h = self.ca.find(self.d, raise_windows=True)
                hit = (h[0], h[1]) if h else None
            except Exception:
                pass
        self.last = hit or self.last
        return hit

    def cancel(self, x, y):
        self.ca.click_at(self.d, x - CANCEL_DX, y)


def sweep(port=OWNER_PORT, name=None, exclude=(), raise_windows=None, why=""):
    """Закрыть «Отменой» все окна «Разрешить» этого Chrome, пока его никто не ждёт.
    Возвращает dict: clean (окна нет), cancelled (сколько закрыли), reason."""
    disp, reason = _display(port)
    if not disp:
        log(f"sweep port={port} {why}: пропуск — {reason}")
        return {"clean": False, "cancelled": 0, "reason": reason}
    sc = Screen(disp)
    if raise_windows is None:
        raise_windows = sc.idle() >= IDLE_RAISE
    n, gone_since, first = 0, None, True
    while n < MAX_CLICKS:
        hit = sc.find(raise_windows and first)
        first = False
        if not hit:
            if gone_since is None:
                gone_since = time.time()
            if time.time() - gone_since >= 2.0:
                log(f"sweep port={port} {why}: окна нет, закрыто {n}")
                return {"clean": True, "cancelled": n, "reason": "окна нет"}
            time.sleep(0.5)
            continue
        gone_since = None
        w = waiting_clients(port, exclude)
        if w:
            reason = "окно может быть живым — ждут ответа: " + ", ".join(w)
            log(f"sweep port={port} {why}: стоп, {reason}; закрыто {n}")
            return {"clean": False, "cancelled": n, "reason": reason}
        sc.cancel(*hit)          # нажатие в первые ~0,5 с после показа окна Chrome игнорирует — тогда просто повтор
        n += 1
        time.sleep(0.8)
    log(f"sweep port={port} {why}: предел {MAX_CLICKS} нажатий, окно всё ещё есть")
    return {"clean": False, "cancelled": n, "reason": f"после {n} нажатий окно всё ещё есть"}


def tombstones(port=None):
    """Записи ожидания умерших демонов: их окно «Разрешить», скорее всего, ещё стоит в очереди Chrome."""
    return [w for w in all_waits() if not _alive(w) and (port is None or w.get("port") == port)]


def before_connect(name, ws, me=None):
    """Перед новым подключением к Chrome владельца. Есть надгробия этого Chrome → убрать очередь.
    Возвращает None (можно подключаться) или причину, почему нельзя (код 75 у вызывающего)."""
    port = port_of(ws)
    dead = tombstones(port)
    if not dead:
        return None
    for w in dead:
        if w.get("ws") != ws:      # Chrome перезапущен (другой адрес) — старых окон с ним нет
            log(f"before-connect {name}: запись {w.get('name')} pid {w.get('pid')} от прежнего Chrome ({w.get('ws')}) снята")
            clear_wait(w["name"], w["pid"])
    dead = tombstones(port)
    if not dead:
        return None
    who = ", ".join(f"{w.get('name')} pid {w.get('pid')} с {w.get('since')}" for w in dead)
    r = sweep(port, name, exclude=(me,) if me else (), why=f"before-connect {name} (умер в ожидании: {who})")
    if r["clean"]:
        for w in dead:
            clear_wait(w["name"], w["pid"])
        return None
    return (f"в Chrome висит окно «Разрешить» от демона, умершего в ожидании ({who}); "
            f"убрать не вышло: {r['reason']}. Новое подключение не делаю, чтобы не плодить окна.")


def after_death(name, pid, ws):
    """Демон умирает, не дождавшись ответа: снять своё окно (и сироты до него)."""
    port = port_of(ws)
    with locked():
        rec = read_wait(name)
        if not rec or rec.get("pid") != pid:
            return None
        r = sweep(port, name, exclude=(pid,), why=f"after-death {name} pid {pid}")
        if r["clean"]:
            clear_wait(name, pid)
        return r


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="allow_sweep.py")
    ap.add_argument("cmd", choices=["sweep", "before-connect", "after-death", "status"])
    ap.add_argument("--port", type=int, default=OWNER_PORT)
    ap.add_argument("--name", default=os.environ.get("BU_NAME", "default"))
    ap.add_argument("--ws", default="")
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--exclude-pid", type=int, action="append", default=[])
    ap.add_argument("--raise", dest="raise_windows", action="store_true", default=None)
    ap.add_argument("--nolock", action="store_true", help="замок уже держит вызывающий (daemon.py)")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps({"waits": [{**w, "alive": _alive(w)} for w in all_waits()],
                          "waiting_clients": waiting_clients(a.port)}, ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "sweep":
        with locked():
            r = sweep(a.port, a.name, a.exclude_pid, a.raise_windows, why="ручной")
            if r["clean"]:
                for w in tombstones(a.port):
                    clear_wait(w["name"], w["pid"])
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r["clean"] else 3
    if a.cmd == "after-death":
        r = after_death(a.name, a.pid, a.ws)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if (r is None or r["clean"]) else 3
    if a.nolock:
        why = before_connect(a.name, a.ws, a.pid or None)
    else:
        with locked():
            why = before_connect(a.name, a.ws, a.pid or None)
    if why:
        print(why)
        return 75
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
