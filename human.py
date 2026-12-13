"""Человеческие действия в браузере (поручение владельца 04.12.2026: «он должен водить мышкой, он должен
подтупливать», иначе аккаунты заблокируют). Для любых задач в Chrome владельца и браузерах брендов:
YouTube Studio, Kijiji, Facebook, LinkedIn.

Что делает:
- курсор идёт к цели по кривой (Безье) с разгоном и торможением, иногда с перелётом и доводкой;
  страница получает настоящие события mousemove/pointermove (CDP), а не JS-клик;
- в Chrome владельца на этой машине тот же путь проходит и системный курсор на экране (XTest, xmouse.py),
  если окно Chrome в фокусе; иначе только события страницы (BH_HUMAN_CURSOR=os|cdp|auto, по умолчанию auto);
- перед кликом пауза 0,4–2 с, кнопка зажата 60–170 мс, точка клика — случайная внутри элемента;
- иногда лишнее движение или прокрутка колесом (human_idle);
- ввод текста по символу с неровным темпом и редкими паузами «подумать» (human_type);
- после загрузки страницы ждёт как человек: прогрузка + 1,5–4 с «осмотреться» (human_wait_page).

Журнал каждого шага с временем — в stdout строками «human HH:MM:SS.s …» (BH_HUMAN_LOG=0 выключает).
Последняя позиция курсора хранится между скриптами в /tmp/bh-human-<агент>.json.

Вызов (helpers уже подгрузили всё, импорт не нужен):
    human_wait_page()
    human_click("#next-button")              # CSS-селектор или (x, y) в координатах окна страницы
    human_click_text("Save", tags="button")  # по видимому тексту
    human_fill("#title textarea", "Hello")   # клик в поле, выделить всё, стереть, набрать по буквам
    human_type("ещё текст")                  # набор в текущий фокус
    human_scroll(400)                         # колесом, несколькими рывками; минус — вверх
    human_idle()                              # случайное лишнее движение/прокрутка (не всегда)
    human_pause(0.8, 2.5)                     # просто пауза (есть и в helpers)
"""
import json, math, os, random, re, subprocess, time
from pathlib import Path

import helpers as _h

_LOG = os.environ.get("BH_HUMAN_LOG", "1") != "0"
_MODE = os.environ.get("BH_HUMAN_CURSOR", "cdp")  # os | cdp | auto; 08.12: по умолчанию cdp — мышь владельца агенты не двигают, иначе их ввод в X считался бы его присутствием (nightgate.owner_present)
_POS_FILE = Path("/tmp") / f"bh-human-{(_h.AGENT or _h.NAME).replace('/', '_')}.json"
_pos = None          # [x, y] в CSS-пикселях окна страницы
_os = None           # _OsCursor или False (выключен), None — ещё не решали


def _t():
    return time.strftime("%H:%M:%S") + f".{int(time.time() * 10) % 10}"


_HLOG_FILE = Path(os.environ.get("BH_HOME", str(Path.home()))) / ".local/state/browser-harness/human.log"   # как у human_guard


def hlog(*a):
    """Строка «human HH:MM:SS …» в вывод скрипта и та же строка в общий журнал human.log (13.12: каждое живое
    действие — промах, заминка, опечатка, чтение ленты — должно быть видно и после прогона)."""
    if _LOG:
        print("human", _t(), *a, flush=True)
    try:
        with _HLOG_FILE.open("a") as fh:
            fh.write(f"{time.strftime('%F %T')}\t{(_h.AGENT or _h.NAME or '?')[:40]}\t{_h.NAME}\t\thlog\t"
                     f"{' '.join(' '.join(map(str, a)).split())[:240]}\n")
    except OSError:
        pass


# ---------------- живость (13.12, владелец: «затупы мышкой, движения, чехарда мышкой, клики не по центру кнопок
# и тп!!!!») ---------------- вероятности переопределяются окружением — тесты ставят 1, чтобы увидеть каждое действие
def _pf(name, default):
    try:
        return max(0.0, min(1.0, float(os.environ.get(name, default))))
    except ValueError:
        return default


_MISS_P = _pf("BH_HUMAN_MISS_P", 0.1)          # промах мимо кнопки и поправка
_DETOUR_P = _pf("BH_HUMAN_DETOUR_P", 0.12)     # крюк в сторону по дороге к цели
_TYPO_P = _pf("BH_HUMAN_TYPO_P", 0.012)        # опечатка на букву (≈ одна на 80 букв), исправляется Backspace
_DISTRACT_P = _pf("BH_HUMAN_DISTRACT_P", 0.04)  # отвлёкся на 2–5 с перед действием
_READ = os.environ.get("BH_HUMAN_READ", "1") != "0"   # чтение ленты на площадках и перечитывание перед публикацией
# у человека свой «прицел»: попадает чуть левее/правее и ниже центра, одинаково за весь сеанс
_AIM = (random.gauss(0, 0.1), random.gauss(0.06, 0.08))
_PUBLISH_RE = re.compile(r"^\s*(post|post now|publish|share|share now|send|tweet|reply|comment|submit|upload|schedule|done|"
                         r"опубликовать|публикация|поделиться|отправить|разместить|запланировать|ответить|"
                         r"комментировать|опублікувати|надіслати|поділитися|відповісти)\s*$", re.I)


def _sleep(s, why=""):
    if why:
        hlog(f"пауза {s:.2f} с ({why})")
    time.sleep(s)


# ---------------- системный курсор ----------------
class _OsCursor:
    """Ставит системный курсор X :0 в точку экрана, соответствующую точке страницы."""

    def __init__(self):
        self.p = subprocess.Popen(["/usr/bin/python3", "-I", str(Path(__file__).parent / "xmouse.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        if (self.p.stdout.readline() or "").strip() != "ready":
            raise RuntimeError("xmouse не запустился")
        self.off = None  # (dx, dy, k): экран = страница*k + d
        self.calibrated = False

    def geometry(self):
        g = _h.js("JSON.stringify({sx:screenX,sy:screenY,ow:outerWidth,oh:outerHeight,iw:innerWidth,ih:innerHeight,"
                  "dpr:devicePixelRatio,vis:document.visibilityState,focus:document.hasFocus()})")
        g = json.loads(g)
        k = g["dpr"] or 1.0
        border = max(0, (g["ow"] - g["iw"]) / 2)
        top = g["oh"] - g["ih"] - border
        self.off = (g["sx"] * k + border * k, g["sy"] * k + top * k, k)
        return g

    def to_screen(self, x, y):
        dx, dy, k = self.off
        return x * k + dx, y * k + dy

    def move(self, x, y):
        sx, sy = self.to_screen(x, y)
        self.p.stdin.write(f"{sx:.0f} {sy:.0f}\n")
        self.p.stdin.flush()

    def calibrate(self, x, y):
        """Курсор в точку → страница сообщает, куда он попал по её мнению → поправка смещения."""
        _h.js("window.__bhm||(window.__bhm=[0,0,0],addEventListener('mousemove',e=>{if(e.isTrusted)"
              "window.__bhm=[e.clientX,e.clientY,Date.now()]},{passive:true,capture:true}))")
        before = (_h.js("(window.__bhm||[0,0,0])[2]") or 0)
        self.move(x, y); time.sleep(0.12)
        self.move(x + 1, y + 1); time.sleep(0.12)
        m = _h.js("window.__bhm")
        if not m or m[2] == before:
            return False
        dx, dy, k = self.off
        ex, ey = (x + 1) - m[0], (y + 1) - m[1]   # где страница увидела курсор относительно задуманного
        self.off = (dx + ex * k, dy + ey * k, k)
        self.calibrated = True
        hlog(f"курсор на экране: поправка {ex:+.0f},{ey:+.0f} px")
        return True

    def close(self):
        try:
            self.p.stdin.write("state\n"); self.p.stdin.flush()
            if (self.p.stdout.readline() or "").strip() == "user":
                hlog("владелец взял мышь — системный курсор отпустил до конца скрипта")
                _oslog("owner grabbed mouse, released")
        except Exception:
            pass
        try:
            self.p.stdin.write("q\n"); self.p.stdin.flush(); self.p.wait(2)
        except Exception:
            try: self.p.kill()
            except Exception: pass


_IDLE_S = int(os.environ.get("BH_HUMAN_IDLE_S", "120"))


def _oslog(msg):
    """Журнал, когда агент брал системный курсор владельца: ~/.local/state/browser-harness/os-cursor.log."""
    try:
        p = Path.home() / ".local/state/browser-harness/os-cursor.log"
        with p.open("a") as fh:
            fh.write(f"{time.strftime('%F %T')}\t{_h.AGENT or _h.NAME}\t{msg}\n")
    except OSError:
        pass


def _os_cursor():
    """Решить один раз за скрипт, двигать ли системный курсор."""
    global _os
    if _os is not None:
        return _os or None
    _os = False
    if _MODE == "cdp" or _h.NAME != "default" or not Path("/usr/bin/python3").exists():
        return None
    try:
        _front()
        c = _OsCursor()
        g = c.geometry()
        if _MODE != "os" and not (g["vis"] == "visible" and g["focus"]):
            hlog("системный курсор не двигаю: окно Chrome не в фокусе (события мыши страница получает)")
            c.close(); return None
        # 05.12, владелец: «подлагивания мышки». Наш XTest-курсор дёргал его мышь, пока он сам за машиной.
        # Двигаем системный курсор, только если он не трогал мышь и клавиатуру IDLE_S секунд; иначе — только CDP.
        c.p.stdin.write("idle\n"); c.p.stdin.flush()
        idle = int((c.p.stdout.readline() or "0").strip() or 0)
        if _MODE != "os" and idle < _IDLE_S * 1000:
            hlog(f"системный курсор не двигаю: владелец за машиной (трогал мышь/клавиатуру {idle / 1000:.0f} с назад)")
            _oslog(f"skip idle={idle}")
            c.close(); return None
        _oslog(f"use idle={idle}")
        _os = c
        import atexit; atexit.register(c.close)
        hlog(f"системный курсор: окно {g['sx']},{g['sy']} {g['ow']}x{g['oh']}, масштаб {g['dpr']}")
        return c
    except Exception as e:
        hlog("системный курсор недоступен:", str(e)[:120])
        return None


# ---------------- геометрия ----------------
def _viewport():
    v = _h.js("[innerWidth,innerHeight]") or [1280, 800]
    return v[0], v[1]


def _load_pos():
    global _pos
    if _pos is None:
        try:
            _pos = json.loads(_POS_FILE.read_text())
        except Exception:
            w, h = _viewport()
            _pos = [random.uniform(w * 0.3, w * 0.7), random.uniform(h * 0.3, h * 0.7)]
    return _pos


def _save_pos():
    try: _POS_FILE.write_text(json.dumps([round(_pos[0], 1), round(_pos[1], 1)]))
    except Exception: pass


def _bezier(p0, p3, n):
    (x0, y0), (x3, y3) = p0, p3
    dist = math.hypot(x3 - x0, y3 - y0)
    bend = dist * random.uniform(0.08, 0.35) * random.choice((-1, 1))
    nx, ny = (-(y3 - y0) / dist, (x3 - x0) / dist) if dist else (0, 0)
    a, b = random.uniform(0.2, 0.4), random.uniform(0.6, 0.85)
    p1 = (x0 + (x3 - x0) * a + nx * bend, y0 + (y3 - y0) * a + ny * bend)
    p2 = (x0 + (x3 - x0) * b + nx * bend * random.uniform(0.3, 1.0), y0 + (y3 - y0) * b + ny * bend * random.uniform(0.3, 1.0))
    pts = []
    for i in range(1, n + 1):
        u = i / n
        t = u * u * (3 - 2 * u)  # разгон и торможение
        t = min(1.0, max(0.0, t + random.uniform(-0.012, 0.012) * (1 - abs(2 * u - 1))))
        mt = 1 - t
        x = mt ** 3 * x0 + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * x3
        y = mt ** 3 * y0 + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * y3
        pts.append((x + random.uniform(-0.6, 0.6), y + random.uniform(-0.6, 0.6)))
    pts[-1] = (x3, y3)
    return pts


_front_ok = False


def _front():
    """Ввод мыши в скрытую (фоновую) вкладку Chrome не обрабатывает и CDP-вызов виснет — вкладку вперёд."""
    global _front_ok
    if _front_ok:
        return
    if _h.js("document.visibilityState") != "visible":
        try: _h.cdp("Target.activateTarget", targetId=_h.current_tab()["targetId"])
        except Exception: pass
        _h.cdp("Page.bringToFront")
        time.sleep(0.6)
        hlog("вкладка выведена вперёд: в фоновую вкладку мышь не доходит")
    _front_ok = True


def _emit(x, y):
    global _pos
    _front()
    _h.cdp("Input.dispatchMouseEvent", type="mouseMoved", x=round(x, 1), y=round(y, 1), button="none")
    c = _os_cursor()
    if c:
        c.move(x, y)
    _pos = [x, y]


def human_move(x, y, why="", quiet=False):
    """Курсор от последней позиции к (x, y) по кривой, с переменной скоростью и иногда перелётом."""
    c = _os_cursor()
    x0, y0 = _load_pos()
    if c and not c.calibrated:
        c.calibrate(x0, y0)
    dist = math.hypot(x - x0, y - y0)
    if dist < 2:
        _emit(x, y); return
    dur = random.uniform(0.25, 0.45) + dist / random.uniform(900, 1700)   # Фиттс по-простому
    overshoot = dist > 250 and random.random() < 0.35
    tx, ty = x, y
    if overshoot:
        ang = math.atan2(y - y0, x - x0)
        o = random.uniform(8, 28)
        tx, ty = x + math.cos(ang) * o + random.uniform(-6, 6), y + math.sin(ang) * o + random.uniform(-6, 6)
    n = max(8, int(dur * random.uniform(55, 75)))
    t0 = time.time(); due = t0
    for px, py in _bezier((x0, y0), (tx, ty), n):
        _emit(px, py)
        due += dur / n * random.uniform(0.6, 1.4)   # по графику: задержка самого CDP входит в шаг
        time.sleep(max(0.0, due - time.time()))
    if overshoot:
        time.sleep(random.uniform(0.08, 0.25))
        for px, py in _bezier((tx, ty), (x, y), random.randint(6, 12)):
            _emit(px, py); time.sleep(random.uniform(0.012, 0.03))
    _save_pos()
    if not quiet: hlog(f"курсор {x0:.0f},{y0:.0f} → {x:.0f},{y:.0f} за {time.time() - t0:.2f} с"
         + (" с перелётом" if overshoot else "") + (f" ({why})" if why else ""))


# ---------------- элементы ----------------
_BOX_JS = """(()=>{const e=%s;if(!e)return null;const r0=e.getBoundingClientRect();
if(r0.bottom<60||r0.top>innerHeight-60||r0.right<0||r0.left>innerWidth)return {off:true,top:r0.top,h:innerHeight};
const r=e.getBoundingClientRect();const t=((e.innerText||e.value||e.getAttribute('aria-label')||'')+'').trim().slice(0,40);
const m=!!e.closest('[role=menu],[role=listbox],[role=menuitem],[role=option],[role=combobox]');
return {x:r.left,y:r.top,w:r.width,h:r.height,t,m}})()"""


def _el(selector):
    return "[...document.querySelectorAll(%s)].find(e=>e.offsetParent!==null||e.getClientRects().length)" % json.dumps(selector)


def _box(expr):
    return _h.js(_BOX_JS % expr)


def _bring_into_view(expr):
    """Элемент вне экрана → докрутить колесом, как человек (с запасом, несколькими рывками)."""
    for _ in range(12):
        b = _box(expr)
        if not b or not b.get("off"):
            return b
        target = b["h"] * random.uniform(0.35, 0.55)
        human_scroll(b["top"] - target, quiet=True)
    # колесо не сдвинуло (элемент во внутреннем контейнере) — по-простому
    _h.js("(()=>{const e=%s;e&&e.scrollIntoView({block:'center',behavior:'smooth'})})()" % expr)
    _sleep(random.uniform(0.5, 0.9))
    return _box(expr)


def _pick_point(b):
    """Случайная точка внутри элемента, ближе к центру (для наведений «просто так»)."""
    cx, cy = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
    x = cx + max(-b["w"] * 0.35, min(b["w"] * 0.35, random.gauss(0, b["w"] / 7)))
    y = cy + max(-b["h"] * 0.3, min(b["h"] * 0.3, random.gauss(0, b["h"] / 7)))
    return x, y


def _aim_point(b):
    """Точка клика как у человека: со смещением «прицела» сеанса и разбросом, никогда не ровно в центр.
    Возвращает (x, y, dx, dy) — dx, dy от центра."""
    w, h = max(1.0, b["w"]), max(1.0, b["h"])
    cx, cy = b["x"] + w / 2, b["y"] + h / 2
    for _ in range(12):
        dx = max(-w * 0.38, min(w * 0.38, (_AIM[0] + random.gauss(0, 0.15)) * w))
        dy = max(-h * 0.32, min(h * 0.32, (_AIM[1] + random.gauss(0, 0.13)) * h))
        if abs(dx) >= max(1.5, w * 0.05) or abs(dy) >= max(1.5, h * 0.08):
            break
    return cx + dx, cy + dy, dx, dy


def _miss_point(b, frm):
    """Точка чуть мимо элемента: за ближним или дальним краем по ходу движения, на 4–16 px."""
    cx, cy = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
    ang = math.atan2(cy - frm[1], cx - frm[0])
    far = random.random() < 0.65          # чаще проскакивает дальше, реже недотягивает
    gap = random.uniform(4, 16)
    if abs(math.cos(ang)) * b["h"] >= abs(math.sin(ang)) * b["w"]:   # подходим сбоку — промах по горизонтали
        side = (1 if math.cos(ang) > 0 else -1) * (1 if far else -1)
        x = cx + side * (b["w"] / 2 + gap)
        y = cy + random.uniform(-b["h"] * 0.4, b["h"] * 0.4)
        where = "правее" if side > 0 else "левее"
    else:                                                             # сверху/снизу — по вертикали
        side = (1 if math.sin(ang) > 0 else -1) * (1 if far else -1)
        y = cy + side * (b["h"] / 2 + gap)
        x = cx + random.uniform(-b["w"] * 0.4, b["w"] * 0.4)
        where = "ниже" if side > 0 else "выше"
    w, h = _viewport()
    return min(w - 2, max(2, x)), min(h - 2, max(2, y)), gap, where


def _dwell(x, y, lo, hi, why="заминка перед кликом", r=1.6):
    """Курсор над кнопкой: наведение и заминка с микродрожью руки (сдвиги на 1–2 px), в конце — в точку клика."""
    d = random.uniform(lo, hi)
    end = time.time() + d
    n = 0
    while time.time() < end - 0.1:
        time.sleep(max(0.0, min(random.uniform(0.07, 0.3), end - time.time() - 0.05)))
        if random.random() < 0.6 and time.time() < end - 0.06:
            _emit(x + random.uniform(-r, r), y + random.uniform(-r, r)); n += 1
    _emit(x, y)
    time.sleep(max(0.0, end - time.time()))
    hlog(f"{why} {d:.2f} с, наведение с микродрожью {n} раз")
    return d, n


def _detour(x, y):
    """Лишнее движение: курсор уходит в сторону от прямой к цели (крюк 80–260 px), задерживается и идёт дальше."""
    x0, y0 = _load_pos()
    w, h = _viewport()
    dist = math.hypot(x - x0, y - y0) or 1.0
    t = random.uniform(0.25, 0.7)
    side = random.choice((-1, 1)) * random.uniform(80, 260)
    mx, my = x0 + (x - x0) * t + (-(y - y0) / dist) * side, y0 + (y - y0) * t + ((x - x0) / dist) * side
    mx, my = min(w - 10, max(10, mx)), min(h - 10, max(10, my))
    human_move(mx, my, quiet=True)
    time.sleep(random.uniform(0.15, 0.7))
    hlog(f"лишнее движение: крюк в сторону через {mx:.0f},{my:.0f} ({abs(side):.0f} px от прямой) и обратно к цели")


def _glance(seconds, why="перечитываю перед публикацией"):
    """Человек перечитывает набранное: курсор медленно ведёт строку слева направо и вниз, без прокрутки."""
    end = time.time() + seconds
    x0, y0 = _load_pos()
    w, h = _viewport()
    n = 0
    while time.time() < end - 0.4:
        lx = min(w - 10, max(10, x0 - random.uniform(60, 260)))
        ly = min(h - 10, max(10, y0 - random.uniform(30, 160) + n * random.uniform(10, 24)))
        human_move(lx, ly, quiet=True)
        human_move(min(w - 10, lx + random.uniform(120, 360)), ly + random.uniform(-4, 4), quiet=True)
        n += 1
        time.sleep(max(0.0, min(random.uniform(0.2, 0.8), end - time.time() - 0.3)))
    time.sleep(max(0.0, end - time.time()))
    hlog(f"{why} {seconds:.1f} с: курсор прошёл по {n} строкам")


# элемент под точкой, которую дал скрипт: кнопка, ссылка, поле — чтобы кликнуть не туда же в самый центр
_AT_JS = """(()=>{const [x,y]=%s;const e=document.elementFromPoint(x,y);if(!e)return null;
const c=e.closest('button,a[href],[role=button],[role=link],[role=menuitem],[role=tab],[role=option],[role=checkbox],[role=radio],[role=switch],input,textarea,select,label,summary,[contenteditable=true],[tabindex]')||e;
const r=c.getBoundingClientRect();if(r.width<8||r.height<8||r.width>720||r.height>280)return null;
if(x<r.left||x>r.right||y<r.top||y>r.bottom)return null;window.__bhAt=c;
const t=((c.innerText||c.value||c.getAttribute('aria-label')||'')+'').trim().slice(0,40);
const m=!!c.closest('[role=menu],[role=listbox],[role=menuitem],[role=option],[role=combobox]');
return {x:r.left,y:r.top,w:r.width,h:r.height,t,m,tag:c.tagName.toLowerCase()}})()"""
_HIT_JS = "(()=>{const e=document.elementFromPoint(%s,%s);return !!(e&&window.__bhAt&&(window.__bhAt===e||window.__bhAt.contains(e)))})()"


def _retarget(x, y):
    """Скрипт дал точку (часто ровно центр кнопки) → случайная точка внутри того же элемента. Нет элемента — та же точка."""
    try:
        b = _h.js(_AT_JS % json.dumps([x, y]))
    except Exception:
        b = None
    if not b:
        return x, y, None
    for _ in range(5):
        nx, ny, dx, dy = _aim_point(b)
        if _h.js(_HIT_JS % (round(nx, 1), round(ny, 1))):
            hlog(f"точка скрипта {x:.0f},{y:.0f} → {nx:.0f},{ny:.0f} внутри <{b.get('tag')}> «{b.get('t', '')[:24]}»")
            return nx, ny, b
    return x, y, b


def _publishing(b):
    return bool(b and _PUBLISH_RE.match((b.get("t") or "").split("\n")[0]))


def human_click(target, pause=(0.3, 1.5), why="", clicks=1):
    """Подвести курсор и кликнуть. target — CSS-селектор (первый видимый), JS-выражение элемента
    вида 'js:document.querySelector(...)' или (x, y). Возвращает точку клика. Нет элемента — RuntimeError.

    Как человек (13.12): изредка отвлекается перед действием; иногда идёт к кнопке крюком; иногда промахивается
    мимо кнопки на 4–16 px и поправляется; над кнопкой — заминка `pause` с микродрожью; клик не в центр (свой
    «прицел» сеанса + разброс, точку (x, y) от скрипта тоже сдвигает внутри того же элемента). Кнопку публикации
    («Опубликовать», Post, Share, Send…) перед кликом перечитывает 1,2–3,5 с, после — смотрит ленту."""
    _front()
    coords = isinstance(target, (tuple, list))
    if not coords and random.random() < _DISTRACT_P:
        human_fidget(random.uniform(2, 5), why="отвлёкся перед действием")
    if coords:
        x, y, b = _retarget(*target)
        label = why or (f"<{b['tag']}> «{b.get('t', '')[:24]}»" if b else f"{x:.0f},{y:.0f}")
    else:
        expr = target[3:] if target.startswith("js:") else _el(target)
        b = _bring_into_view(expr)
        if not b or b.get("off") or not b.get("w"):
            raise RuntimeError(f"human_click: нет видимого элемента {target}")
        x, y, _dx, _dy = _aim_point(b)
        label = why or target[:60]
    menu = bool(b and b.get("m"))      # пункт открытого меню: уход курсора в сторону может закрыть меню
    if not menu and random.random() < _DETOUR_P and math.hypot(x - _load_pos()[0], y - _load_pos()[1]) > 120:
        _detour(x, y)
    elif not menu and random.random() < 0.08:
        # по координатам — только лишнее движение: прокрутка сдвинула бы страницу под заданной точкой (08.12)
        human_idle(force=True, move_only=coords)
    if b and not menu and random.random() < _MISS_P:
        mx, my, gap, where = _miss_point(b, _load_pos())
        human_move(mx, my, why=f"{label}, мимо")
        time.sleep(random.uniform(0.15, 0.55))
        human_move(x, y, quiet=True)
        hlog(f"промах мимо кнопки {label}: встал на {gap:.0f} px {where} края → поправка в {x:.0f},{y:.0f}")
    else:
        human_move(x, y, why=label)
    publish = _READ and _publishing(b)
    if publish:
        _glance(random.uniform(1.2, 3.5))
        human_move(x, y, quiet=True)
    _dwell(x, y, *pause)
    for i in range(clicks):
        _h.cdp("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=i + 1)
        time.sleep(random.uniform(0.06, 0.17))
        _h.cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=i + 1)
        if i + 1 < clicks:
            time.sleep(random.uniform(0.09, 0.16))
    off = ""
    if b and b.get("w"):
        off = f" (от центра {x - (b['x'] + b['w'] / 2):+.0f},{y - (b['y'] + b['h'] / 2):+.0f} px при кнопке {b['w']:.0f}×{b['h']:.0f})"
    hlog(f"клик {label} в {x:.0f},{y:.0f}{off}")
    if publish:
        try:
            time.sleep(random.uniform(1.0, 2.2))
            human_read(random.uniform(3, 7), why="после публикации смотрю ленту")
        except Exception as e:
            hlog("чтение после публикации прервано:", str(e)[:80])
    return x, y


def human_read(seconds=None, back=True, why="читаю ленту"):
    """Чтение ленты: колесо вниз порциями, между ними «читает» 0,8–3 с (курсор ведёт строки), изредка
    возвращается немного вверх; back=True — в конце обратно к исходной прокрутке (координаты скрипта не съедут).
    Страница без прокрутки или фоновая вкладка — просто живое ожидание."""
    seconds = seconds if seconds is not None else random.uniform(4, 10)
    if not _visible():
        time.sleep(seconds); return 0
    room = _h.js("Math.max(0,(document.scrollingElement||document.documentElement).scrollHeight-innerHeight-scrollY)") or 0
    if room < 120:
        human_fidget(seconds, why=f"{why} (прокручивать нечего)")
        return 0
    end = time.time() + seconds
    y0 = _h.js("scrollY") or 0
    w, h = _viewport()
    downs = ups = 0
    while time.time() < end - 1.2:
        if downs and random.random() < 0.18:
            human_scroll(-random.uniform(80, 220), quiet=True); ups += 1
        else:
            human_scroll(random.uniform(180, 520), quiet=True); downs += 1
        t_read = min(random.uniform(0.8, 3.0), max(0.0, end - time.time() - 1.0))
        t_end = time.time() + t_read
        while time.time() < t_end - 0.3:      # глаза по строкам — курсор следом
            x, y = _load_pos()
            human_move(min(w - 10, max(10, x + random.uniform(-160, 200))),
                       min(h - 10, max(10, y + random.uniform(-60, 90))), quiet=True)
            time.sleep(max(0.0, min(random.uniform(0.2, 0.9), t_end - time.time())))
        time.sleep(max(0.0, t_end - time.time()))
    moved = (_h.js("scrollY") or 0) - y0
    if back and abs(moved) > 1:
        time.sleep(random.uniform(0.3, 0.8))
        for _ in range(4):
            human_scroll(-moved, quiet=True)
            moved = (_h.js("scrollY") or 0) - y0
            if abs(moved) <= 2:
                break
    time.sleep(max(0.0, end - time.time()))
    hlog(f"{why} {seconds:.1f} с: прокруток вниз {downs}, вверх {ups}" + (", вернулся к началу" if back else ""))
    return downs + ups


def human_click_text(text, tags="button,[role=button],a,[role=menuitem],[role=option],[role=radio],tp-yt-paper-radio-button",
                     exact=True, **kw):
    """Клик по видимому элементу с таким текстом (exact — точное совпадение после trim)."""
    cond = "x.innerText.trim()===%s" if exact else "x.innerText.includes(%s)"
    expr = "[...document.querySelectorAll(%s)].find(x=>(x.offsetParent!==null)&&%s)" % (json.dumps(tags), cond % json.dumps(text))
    return human_click("js:" + expr, why=kw.pop("why", text[:40]), **kw)


def human_scroll(dy, quiet=False):
    """Прокрутка колесом несколькими рывками с неровным шагом (dy > 0 — вниз)."""
    x, y = _load_pos()
    w, h = _viewport()
    if not (0 < x < w and 0 < y < h):
        human_move(random.uniform(w * 0.35, w * 0.65), random.uniform(h * 0.35, h * 0.6), why="к середине для прокрутки")
        x, y = _pos
    _front()
    left, sign = abs(dy), (1 if dy > 0 else -1)
    while left > 1:
        step = min(left, random.choice((100, 100, 120, 80, 150)) * random.uniform(0.8, 1.2))
        _h.cdp("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=sign * step)
        left -= step
        time.sleep(random.uniform(0.05, 0.2) if random.random() < 0.8 else random.uniform(0.3, 0.7))
    time.sleep(random.uniform(0.25, 0.6))
    if not quiet:
        hlog(f"прокрутка {dy:+.0f}")


def human_wait_page(lo=1.5, hi=4.0, timeout=20):
    """После перехода: пока грузится — мышь шевелится «от нетерпения»; потом 1,5–4 с «осмотреться»
    (курсор по соседним ссылкам и кнопкам, иногда чуть прокрутить и вернуть)."""
    t0 = time.time()
    _h.wait_for_load(timeout)      # в helpers ожидание загрузки само зовёт human_fidget
    hlog(f"страница загрузилась за {time.time() - t0:.1f} с, осматриваюсь")
    if not read_on_arrival(max(lo, 3), max(hi, 7)):
        human_fidget(random.uniform(lo, hi))


_READ_DONE = set()


def read_on_arrival(lo=2.5, hi=6.0, p=0.7):
    """Первый заход на страницу площадки (human_sites.txt) в этом скрипте: с вероятностью p — почитать ленту и
    вернуться наверх, прежде чем что-то нажимать (13.12: «чтение ленты перед публикацией»). Было чтение — True."""
    if not _READ:
        return False
    try:
        url = (_h.js("location.origin+location.pathname") or "").rstrip("/")
    except Exception:
        return False
    if not url or url in _READ_DONE or not _guarded_here():
        return False
    _READ_DONE.add(url)
    if random.random() >= p:
        return False
    human_read(random.uniform(lo, hi), back=True, why="зашёл на страницу: читаю ленту перед действиями")
    return True


def _guarded_here():
    """Площадка с аккаунтом (human_sites.txt) — там читаем ленту и перечитываем перед публикацией."""
    try:
        import human_guard
        return human_guard.guarded(_h.js("location.hostname") or "")
    except Exception:
        return False


# ---------------- ожидание «от нетерпения» (владелец 08.12: «если он ждёт какой-то загрузки, то он может
# мышкой пошарудить немножко от нетерпения») ----------------
_NEAR_JS = """(()=>{const [px,py]=%s;const out=[];for(const e of document.querySelectorAll('a[href],button,[role=button],[role=tab],[role=link]')){
if(e.closest('[aria-haspopup],[role=menu]'))continue;const r=e.getBoundingClientRect();if(r.width<8||r.height<8||r.bottom<40||r.top>innerHeight-40||r.right<0||r.left>innerWidth)continue;
const cx=r.left+r.width/2,cy=r.top+r.height/2,d=Math.hypot(cx-px,cy-py);if(d>40&&d<380)out.push([r.left,r.top,r.width,r.height,d]);if(out.length>40)break}
return out})()"""


def _visible():
    try:
        return _h.js("document.visibilityState") == "visible"
    except Exception:
        return False


def human_fidget(seconds, why="ожидание"):
    """Ждать `seconds`, как ждёт человек: мелкие подёргивания мыши, курсор на соседние ссылки и кнопки
    (наведение без клика), изредка прокрутка чуть вниз и назад, иногда просто замереть.
    Фоновую вкладку не трогает: там мышь не доходит — просто пауза."""
    end = time.time() + max(0.0, seconds)
    if seconds < 0.5 or not _visible():
        time.sleep(max(0.0, end - time.time())); return 0
    n = 0
    try:
        w, h = _viewport()
        start = list(_load_pos())
        while time.time() < end - 0.9:
            r = random.random()
            x, y = _load_pos()
            if r < 0.45:          # подёргивание на 5–40 px
                ang = random.uniform(0, 2 * math.pi); d = random.uniform(5, 40)
                human_move(min(w - 5, max(5, x + math.cos(ang) * d)), min(h - 5, max(5, y + math.sin(ang) * d)), quiet=True)
                n += 1
            elif r < 0.7:         # курсор на соседнюю ссылку/кнопку, без клика
                near = _h.js(_NEAR_JS % json.dumps([x, y])) or []
                if near:
                    b = random.choice(near)
                    human_move(*_pick_point({"x": b[0], "y": b[1], "w": b[2], "h": b[3]}), quiet=True); n += 1
            elif r < 0.8 and time.time() < end - 2:   # чуть прокрутить и вернуть
                y0 = _h.js("scrollY") or 0
                d = random.uniform(40, 140) * (1 if y0 < 150 else random.choice((-1, 1)))
                human_scroll(d, quiet=True)
                back = (_h.js("scrollY") or 0) - y0
                if abs(back) > 1:
                    time.sleep(random.uniform(0.3, 0.9)); human_scroll(-back, quiet=True)
                n += 1
            time.sleep(max(0.0, min(end - time.time(), random.uniform(0.3, 1.4))))
        # курсор вернуть туда, где он был: после паузы скрипт часто жмёт в ту же точку
        x1, y1 = _load_pos()
        if n and start and math.hypot(x1 - start[0], y1 - start[1]) > 2:
            human_move(start[0], start[1], quiet=True)
    except Exception as e:           # страница ушла на загрузку посреди движения — просто доживаем паузу
        hlog("шевеление прервано:", str(e)[:80])
    time.sleep(max(0.0, end - time.time()))
    if n:
        hlog(f"{why} {seconds:.1f} с: мышь шевелилась {n} раз")
    return n


def human_idle(force=False, p=0.3, move_only=False):
    """С вероятностью p (или всегда при force) — короткое шевеление: курсор по соседним элементам,
    подёргивание или прокрутка туда-обратно (move_only — без прокрутки)."""
    if not force and random.random() > p:
        return
    if move_only:
        w, h = _viewport()
        human_move(random.uniform(w * 0.15, w * 0.85), random.uniform(h * 0.15, h * 0.85), why="просто так")
        _sleep(random.uniform(0.2, 0.9))
        return
    human_fidget(random.uniform(0.8, 2.5), why="пауза")


# ---------------- клавиатура ----------------
def _key(type_, key, code, vk, text=None, mods=0, commands=None):
    p = dict(type=type_, key=key, code=code, windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk, modifiers=mods)
    if text:
        p.update(text=text, unmodifiedText=text)
    if commands:
        p["commands"] = commands
    _h.cdp("Input.dispatchKeyEvent", **p)


def _code(ch):
    if ch.isascii() and ch.isalpha():
        return "Key" + ch.upper(), ord(ch.upper())
    if ch.isdigit():
        return "Digit" + ch, ord(ch)
    if ch == " ":
        return "Space", 32
    return "", 0


def human_key(key, mods=0):
    """Одна клавиша: Enter, Tab, Backspace, Escape, стрелки; mods: 2=Ctrl, 8=Shift."""
    vk, code, text = _h._KEYS.get(key, (ord(key.upper()[0]) if len(key) == 1 else 0, key, ""))
    if len(key) == 1 and key.isalpha():
        code = "Key" + key.upper()
    cmd = ["selectAll"] if (key.lower() == "a" and mods == 2) else None
    _key("rawKeyDown" if not text or mods else "keyDown", key, code, vk, None if mods else text, mods, cmd)
    time.sleep(random.uniform(0.05, 0.12))
    _key("keyUp", key, code, vk, None, mods)


_ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm", "йцукенгшщзхъ", "фывапролджэ", "ячсмитьбю")


def _neighbor(ch):
    """Соседняя клавиша на той же раскладке (QWERTY / ЙЦУКЕН) — как промахивается палец. Нет соседа — None."""
    lo = ch.lower()
    for ri, row in enumerate(_ROWS):
        i = row.find(lo)
        if i < 0:
            continue
        opts = [row[j] for j in (i - 1, i + 1) if 0 <= j < len(row)]
        other = ri + 1 if ri % 3 < 2 else ri - 1                  # ряд ниже (у нижнего — выше)
        if 0 <= i < len(_ROWS[other]) and random.random() < 0.3:
            opts.append(_ROWS[other][i])
        n = random.choice(opts)
        return n.upper() if ch.isupper() else n
    return None


def _typo_ok(text):
    """Опечатки только в обычном тексте: адреса, ссылки, логины, коды и пароли печатаем без ошибок."""
    if len(text) < 8 or not re.search(r"\s", text.strip()) or re.search(r"https?://|www\.|\S@\S|[\\=<>{}]|^\S*[/:]\S*$", text):
        return False
    try:
        return not _h.js("(()=>{const e=document.activeElement;return !!e&&(e.type==='password'||e.type==='email'||e.type==='url'"
                         "||/pass|mail|url|code|otp|login|user/i.test((e.name||'')+(e.id||'')+(e.autocomplete||'')))})()")
    except Exception:
        return True


def _press_char(ch):
    if ch == "\n":
        human_key("Enter")
    elif ch.isascii() and ch.isprintable():
        code, vk = _code(ch)
        _key("keyDown", ch, code, vk, ch)
        time.sleep(random.uniform(0.02, 0.07))
        _key("keyUp", ch, code, vk)
    else:
        _h.cdp("Input.insertText", text=ch)


def human_type(text, wpm=None, typos=None):
    """Набор по символу: темп свой на каждое слово (то быстрее, то медленнее), длиннее после пробела и знаков,
    изредка пауза 0,5–1,8 с «подумать». Редкие опечатки соседней клавишей: иногда сразу, иногда через 1–2 буквы
    человек замечает, стирает Backspace и печатает верно (typos=False — без опечаток; адреса, ссылки, пароли —
    всегда без). Перевод строки — Enter. Не-ASCII (кириллица, эмодзи) — тоже по букве."""
    _front()
    t0 = time.time(); thinks = 0; fixes = 0; bs = 0
    base = 12.0 / wpm if wpm else random.uniform(0.11, 0.19)  # сек на символ: 65–110 слов в минуту
    allow = _TYPO_P > 0 and (typos if typos is not None else _typo_ok(text))
    word = random.lognormvariate(0, 0.22)
    i = 0
    while i < len(text):
        ch = text[i]
        if allow and i > 2 and ch.isalpha() and random.random() < _TYPO_P and (wrong := _neighbor(ch)):
            _press_char(wrong)
            extra = 0
            while extra < random.choice((0, 0, 1, 1, 2)) and i + 1 + extra < len(text) and text[i + 1 + extra].isalpha():
                time.sleep(random.lognormvariate(math.log(base), 0.35))
                _press_char(text[i + 1 + extra]); extra += 1
            time.sleep(random.uniform(0.25, 0.9))                                   # заметил
            for _ in range(extra + 1):
                human_key("Backspace"); bs += 1
                time.sleep(random.uniform(0.07, 0.16))
            time.sleep(random.uniform(0.1, 0.35))
            fixes += 1
            hlog(f"опечатка: «{wrong}» вместо «{ch}»" + (f" и ещё {extra} букв(ы)" if extra else "")
                 + f" → Backspace ×{extra + 1}, исправил")
        _press_char(ch)
        if ch in " \n":
            word = random.lognormvariate(0, 0.22)          # новое слово — свой темп
        d = random.lognormvariate(math.log(base * word), 0.4)
        if ch in " .,!?\n":
            d += random.uniform(0.03, 0.18)
        if random.random() < 0.025 and i > 3:
            d += random.uniform(0.5, 1.8); thinks += 1
        time.sleep(min(d, 2.5))
        i += 1
    hlog(f"набор {len(text)} симв за {time.time() - t0:.1f} с, пауз «подумать» {thinks}, опечаток {fixes}"
         + (f" (исправлены, Backspace ×{bs})" if fixes else ""))


def human_fill(target, text, clear=True, **kw):
    """Клик в поле → (выделить всё и стереть) → набрать по букве. Возвращает точку клика."""
    pt = human_click(target, **kw)
    _sleep(random.uniform(0.25, 0.7))
    if clear:
        human_key("a", mods=2)
        time.sleep(random.uniform(0.15, 0.4))
        human_key("Backspace")
        time.sleep(random.uniform(0.2, 0.6))
    human_type(text)
    return pt


def human_cursor_off():
    """Отпустить системный курсор (конец скрипта делает это сам)."""
    global _os
    if _os:
        _os.close()
    _os = None


__all__ = ["human_move", "human_click", "human_click_text", "human_scroll", "human_idle", "human_wait_page", "human_fidget",
           "human_key", "human_type", "human_fill", "human_cursor_off", "human_read", "hlog"]
