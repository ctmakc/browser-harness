"""Человеческий ввод по умолчанию (закон владельца 08.12.2026: «иногда он включается и работает нормально,
а иногда просто всё по старинке, клики по точкам ... нам подсносят мои профили»).

До 08.12 human.py был необязательным: скрипты агентов звали click(x,y), type_text(), js("...click()"),
cdp("Input.insertText") — и страница видела робота. Теперь helpers подключает этот сторож, и:

1) Везде (любой сайт) обычные функции helpers сами идут через human.py:
   click(x, y)         → human_click((x, y)): курсор по кривой, заминка с микродрожью, кнопка зажата 60–170 мс;
                         точка (x, y) — обычно центр кнопки — сдвигается в случайную точку внутри той же кнопки,
                         изредка промах мимо и поправка, крюк в сторону (13.12, владелец: «клики не по центру»);
   type_text(text)     → human_type(text): по буквам с живыми паузами; длиннее BH_PASTE_OVER (400)
                         символов — пауза и вставка целиком, как из буфера;
   press_key(key)      → короткая пауза перед клавишей;
   scroll(x, y, dy)    → курсор к точке и прокрутка колесом рывками;
   dispatch_key(...)   → на площадке из списка: клик в поле и настоящая клавиша вместо JS-события.
2) На площадках из human_sites.txt (Facebook, Instagram, LinkedIn, YouTube, TikTok, Kijiji, Google, X,
   Reddit, Marketplace…) ловится и сырой ввод мимо функций:
   cdp("Input.dispatchMouseEvent", type="mousePressed")  → перед нажатием курсор доводится к точке и пауза;
   cdp("Input.dispatchMouseEvent", type="mouseMoved")    → курсор идёт к точке по кривой (13.12), без прыжка;
   cdp("Input.insertText", text=...)                      → набор по буквам (или вставка с паузой);
   js("....click()")                                      → JS-клики перехватываются, по каждому элементу —
                                                            human_click; невидимый элемент — JS-клик с записью;
   js("...dispatchEvent(new MouseEvent('click'))")      → то же: элемент прокликивается курсором.
3) Нужен именно сырой ввод (редкий случай) — с причиной, она пишется в журнал:
       with raw_input("почему"):  ...           # или BH_RAW_INPUT="почему" в окружении
4) Ожидания живые: wait(), human_pause() и wait_for_load() шевелят мышью «от нетерпения» (human_fidget:
   подёргивания, курсор на соседние ссылки и кнопки без клика, изредка прокрутка туда-обратно) — владелец 08.12.
5) Журнал: ~/.local/state/browser-harness/human.log (время, агент, сайт, что сделано) + строки «human …»
   в выводе скрипта. BH_HUMAN=off выключает пункт 1 (пункты 2–3 остаются), BH_HUMAN_TEST_HOSTS=хост,хост —
   добавить тестовые хосты к списку (для проверочной страницы).
"""
import contextlib, functools, json, os, random, re, time
from pathlib import Path

_DIR = Path(__file__).parent
_SITES_FILE = _DIR / "human_sites.txt"
_LOG_FILE = Path(os.environ.get("BH_HOME", str(Path.home()))) / ".local/state/browser-harness/human.log"
_PASTE_OVER = int(os.environ.get("BH_PASTE_OVER", "400"))

_depth = 0            # >0 — идёт человеческое действие human.py: его собственные CDP-вызовы не трогаем
_raw_why = None       # with raw_input("…")
_host_cache = (0.0, "")
_h = _hm = None
_orig = {}
_shift = {}          # сырой клик сдвинут с центра: (x, y) скрипта → точка нажатия, для отпускания кнопки


class RawInputBlocked(RuntimeError):
    """Оставлен для совместимости импорта; с 08.12 (второе слово владельца) сторож ничего не отбивает."""


def _sites():
    out = set()
    try:
        for line in _SITES_FILE.read_text().splitlines():
            line = line.split("#", 1)[0].strip().lower()
            if line:
                out.add(line)
    except OSError:
        pass
    for x in os.environ.get("BH_HUMAN_TEST_HOSTS", "").split(","):
        if x.strip():
            out.add(x.strip().lower())
    return out


SITES = _sites()


def guarded(host):
    host = (host or "").lower().strip(".")
    return any(host == s or host.endswith("." + s) for s in SITES)


def _agent():
    return (getattr(_h, "AGENT", None) or getattr(_h, "NAME", "") or "?")[:40]


def jlog(event, host="", detail=""):
    """Строка в общий журнал human.log и в вывод скрипта."""
    try:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a") as fh:
            fh.write(f"{time.strftime('%F %T')}\t{_agent()}\t{getattr(_h, 'NAME', '')}\t{host}\t{event}\t{' '.join(str(detail).split())[:200]}\n")
    except OSError:
        pass
    if os.environ.get("BH_HUMAN_LOG", "1") != "0":
        print("human", time.strftime("%H:%M:%S"), f"[{event}]", host, detail[:120], flush=True)


def _host(session_id=None):
    """Хост текущей страницы (кэш 1 с). Вызов идёт мимо сторожа."""
    global _host_cache
    if session_id is None and time.time() - _host_cache[0] < 1.0:
        return _host_cache[1]
    try:
        r = _orig["cdp"]("Runtime.evaluate", session_id=session_id, expression="location.hostname", returnByValue=True)
        h = (r.get("result") or {}).get("value") or ""
    except Exception:
        h = ""
    if session_id is None:
        _host_cache = (time.time(), h)
    return h


def _raw_env():
    return _raw_why or os.environ.get("BH_RAW_INPUT") or None


@contextlib.contextmanager
def raw_input(why):
    """Сырой ввод на площадке из списка — только так, с причиной. Каждый вызов пишется в журнал."""
    global _raw_why
    if not why or len(str(why).strip()) < 3:
        raise ValueError("raw_input: нужна причина словами")
    prev, _raw_why = _raw_why, str(why)
    jlog("raw-on", _host(), str(why))
    try:
        yield
    finally:
        _raw_why = prev


@contextlib.contextmanager
def _human_ctx():
    global _depth
    _depth += 1
    try:
        yield
    finally:
        _depth -= 1


def _wrap_human(fn):
    @functools.wraps(fn)
    def w(*a, **kw):
        with _human_ctx():
            return fn(*a, **kw)
    return w


_CLICK_RE = re.compile(r"\.click\s*\(\s*\)")
_DISPATCH_RE = re.compile(r"dispatchEvent\s*\(\s*new\s+(Mouse|Pointer)Event\s*\(\s*['\"](click|mousedown|mouseup|pointerdown|pointerup)")
_INSTALL_JS = ("(()=>{const W=window;if(!W.__bhOrigClick)W.__bhOrigClick=HTMLElement.prototype.click;"
               "if(!W.__bhOrigDispatch)W.__bhOrigDispatch=EventTarget.prototype.dispatchEvent;W.__bhClicks=[];"
               "const add=e=>{if(W.__bhClicks[W.__bhClicks.length-1]!==e)W.__bhClicks.push(e)};"
               "HTMLElement.prototype.click=function(){add(this)};"
               "EventTarget.prototype.dispatchEvent=function(ev){if(this instanceof Element&&(ev instanceof MouseEvent)&&"
               "/^(click|dblclick|mousedown|mouseup|pointerdown|pointerup)$/.test(ev.type)){add(this);return true}"
               "return W.__bhOrigDispatch.call(this,ev)};return 1})()")
_RESTORE_JS = ("(()=>{const W=window;if(W.__bhOrigClick)HTMLElement.prototype.click=W.__bhOrigClick;"
               "if(W.__bhOrigDispatch)EventTarget.prototype.dispatchEvent=W.__bhOrigDispatch;return (W.__bhClicks||[]).length})()")


def _paste(text):
    """Длинный текст — как вставка из буфера: пауза «скопировал», один ввод, пауза после."""
    _hm._sleep(random.uniform(0.6, 1.6), "перед вставкой текста")
    _orig["cdp"]("Input.insertText", text=text)
    _hm.hlog(f"вставка {len(text)} симв целиком (как из буфера)")
    time.sleep(random.uniform(0.4, 1.0))


def _type(text):
    with _human_ctx():
        if len(text) > _PASTE_OVER:
            _paste(text)
        else:
            _hm.human_type(text)


def _js_clicks(method, session_id, params, host):
    """JS-клики на площадке из списка: перехватить элементы и прокликать их курсором."""
    c = _orig["cdp"]
    c("Runtime.evaluate", session_id=session_id, expression=_INSTALL_JS, returnByValue=True)
    try:
        r = c(method, session_id=session_id, **params)
    finally:
        n = (c("Runtime.evaluate", session_id=session_id, expression=_RESTORE_JS, returnByValue=True)
             .get("result") or {}).get("value") or 0
    if session_id is not None:      # клики внутри iframe: курсором не попасть по координатам окна — отпускаем с записью
        if n:
            c("Runtime.evaluate", session_id=session_id, returnByValue=True,
              expression="(window.__bhClicks||[]).forEach(e=>window.__bhOrigClick.call(e))")
            jlog("js-click-iframe", host, f"{n} клик(ов) в iframe прошли JS-кликом")
        return r
    for i in range(n):
        expr = f"window.__bhClicks[{i}]"
        vis = c("Runtime.evaluate", returnByValue=True,
                expression=f"(()=>{{const e={expr};return !!(e&&e.isConnected&&e.getClientRects().length)}})()")
        if (vis.get("result") or {}).get("value"):
            with _human_ctx():
                _hm.human_click("js:" + expr, why="JS-клик → курсор")
            jlog("js-click→human", host, f"элемент {i + 1}/{n}")
        else:
            c("Runtime.evaluate", returnByValue=True, expression=f"window.__bhOrigClick.call({expr})")
            jlog("js-click-hidden", host, f"элемент {i + 1}/{n} невидим (скрытая ссылка/поле) — JS-клик")
    return r


def _cdp(method, session_id=None, **params):
    if _depth or not _hm:
        return _orig["cdp"](method, session_id, **params)
    if method == "Input.dispatchMouseEvent" and params.get("type") == "mousePressed":
        host = _host()
        if guarded(host):
            why = _raw_env()
            if why:
                jlog("raw-click", host, f"{params.get('x')},{params.get('y')} флаг: {why}")
            else:
                # 13.12: точка скрипта (обычно центр кнопки) → случайная точка внутри той же кнопки; отпускание кнопки
                # мыши с теми же координатами придёт туда же (_shift)
                x, y = float(params.get("x", 0)), float(params.get("y", 0))
                k = (round(x, 1), round(y, 1))
                last = _shift.get("last")
                if last and last[0] == k and time.time() - last[2] < 1.5:
                    nx, ny = last[1]          # второе нажатие двойного клика — в ту же точку, без нового подхода
                else:
                    with _human_ctx():
                        nx, ny, _b = _hm._retarget(x, y)
                        _hm.human_move(nx, ny, why="сырой клик → курсор")
                        _hm._dwell(nx, ny, 0.3, 1.4)
                _shift[k] = (nx, ny)
                _shift["last"] = (k, (nx, ny), time.time())
                params = dict(params, x=nx, y=ny)
                jlog("raw-click→human", host, f"{x:.0f},{y:.0f} → {nx:.0f},{ny:.0f}")
    elif (method == "Input.dispatchMouseEvent" and params.get("type") == "mouseMoved"
          and params.get("button", "none") == "none" and not params.get("buttons")):
        # 13.12: сырой перенос мыши (скрипт ставит курсор в точку прыжком перед нажатием) — на площадке из списка
        # курсор идёт туда по кривой; перетаскивание с зажатой кнопкой не трогаем
        host = _host()
        if guarded(host) and not _raw_env():
            x, y = float(params.get("x", 0)), float(params.get("y", 0))
            with _human_ctx():
                _hm.human_move(x, y, why="сырой перенос мыши → кривая")
            return {}
    elif method == "Input.dispatchMouseEvent" and params.get("type") == "mouseReleased" and len(_shift) > ("last" in _shift):
        k = (round(float(params.get("x", 0)), 1), round(float(params.get("y", 0)), 1))
        if k in _shift:
            nx, ny = _shift.pop(k)
            params = dict(params, x=nx, y=ny)
            if _shift.get("last"):
                _shift["last"] = (_shift["last"][0], _shift["last"][1], time.time())
    elif method == "Input.insertText" and len(params.get("text") or "") > 1:
        host = _host()
        if guarded(host):
            why = _raw_env()
            if why:
                jlog("raw-insert", host, f"{len(params['text'])} симв, флаг: {why}")
            else:
                jlog("insertText→human", host, f"{len(params['text'])} симв")
                _type(params["text"])
                return {}
    elif method == "Runtime.evaluate":
        expr = params.get("expression") or ""
        if ("click" in expr or "dispatchEvent" in expr) and (_CLICK_RE.search(expr) or _DISPATCH_RE.search(expr)):
            host = _host(session_id)
            if guarded(host):
                why = _raw_env()
                if why:
                    jlog("raw-js", host, f"флаг: {why}; {expr[:80]}")
                else:
                    return _js_clicks(method, session_id, params, host)
    return _orig["cdp"](method, session_id, **params)


# ---------- обычные функции helpers → человеческие ----------
def _off():
    return os.environ.get("BH_HUMAN", "on").lower() in ("off", "0", "no")


def click(x, y, button="left", clicks=1):
    if _off() or button != "left" or _raw_env():
        if _raw_env():
            jlog("raw-click", _host(), f"{x},{y} флаг: {_raw_env()}")
        with _human_ctx():
            return _orig["click"](x, y, button=button, clicks=clicks)
    with _human_ctx():
        _hm.human_click((x, y), clicks=clicks)


def type_text(text):
    if _off() or _raw_env() or len(text) <= 1:
        with _human_ctx():
            return _orig["type_text"](text)
    _type(text)


def press_key(key, modifiers=0):
    if not _off():
        time.sleep(random.uniform(0.12, 0.5))
    with _human_ctx():
        return _orig["press_key"](key, modifiers)


def scroll(x, y, dy=-300, dx=0):
    if _off() or dx:
        with _human_ctx():
            return _orig["scroll"](x, y, dy=dy, dx=dx)
    with _human_ctx():
        _hm.human_move(x, y, why="к месту прокрутки")
        _hm.human_scroll(dy)


def dispatch_key(selector, key="Enter", event="keypress"):
    host = _host()
    if not guarded(host) or _raw_env():
        if guarded(host):
            jlog("raw-dispatch-key", host, f"{selector} {key} флаг: {_raw_env()}")
        return _orig["dispatch_key"](selector, key, event)
    with _human_ctx():
        _hm.human_click(selector, pause=(0.2, 0.8))
        time.sleep(random.uniform(0.15, 0.5))
        _hm.human_key(key)
    jlog("dispatch_key→human", host, f"{selector} {key}")


def wait(seconds=1.0):
    """Пауза, как у человека: мышь шевелится (human_fidget), фоновую вкладку не трогает."""
    if _off() or seconds < 0.6:
        return time.sleep(seconds)
    with _human_ctx():
        _hm.human_fidget(seconds)


def human_pause(lo=0.8, hi=2.5):
    wait(random.uniform(lo, hi))


def wait_for_load(timeout=15.0):
    """Ждать загрузку страницы и пока ждём — шевелить мышью «от нетерпения»."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if _orig["js"]("document.readyState") == "complete":
                if not _off():      # 13.12: первый заход на страницу площадки — почитать ленту, потом действовать
                    with _human_ctx():
                        try:
                            _hm.read_on_arrival()
                        except Exception as e:
                            _hm.hlog("чтение ленты прервано:", str(e)[:80])
                return True
        except Exception:
            pass
        if _off():
            time.sleep(0.3)
        else:
            with _human_ctx():
                _hm.human_fidget(min(random.uniform(0.6, 1.4), max(0.0, deadline - time.time())), why="грузится")
    return False


def install(helpers_mod, human_mod):
    """Подключить сторож. Зовётся в конце helpers.py после подгрузки human.py."""
    global _h, _hm
    if _orig:
        return
    _h, _hm = helpers_mod, human_mod
    for name in ("cdp", "click", "type_text", "press_key", "scroll", "dispatch_key", "js", "wait", "wait_for_load", "human_pause"):
        if hasattr(helpers_mod, name):
            _orig[name] = getattr(helpers_mod, name)
    helpers_mod.cdp = _cdp
    for name, fn in (("click", click), ("type_text", type_text), ("press_key", press_key),
                     ("scroll", scroll), ("dispatch_key", dispatch_key), ("wait", wait),
                     ("wait_for_load", wait_for_load), ("human_pause", human_pause)):
        if name in _orig:
            setattr(helpers_mod, name, fn)
    # действия самого human.py — без перехвата (у него свои CDP-вызовы ввода)
    # helpers уже сделал `from human import *` — обёрнутые версии кладём и туда, чтобы скрипты получили их
    for name in list(vars(human_mod)):
        if name.startswith("human_") and callable(getattr(human_mod, name)):
            w = _wrap_human(getattr(human_mod, name))
            setattr(human_mod, name, w)
            if hasattr(helpers_mod, name):
                setattr(helpers_mod, name, w)
    helpers_mod.raw_input = raw_input
    helpers_mod.RawInputBlocked = RawInputBlocked
    helpers_mod.human_sites_guarded = guarded
