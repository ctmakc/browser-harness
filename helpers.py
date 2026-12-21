"""Browser control via CDP. Read, edit, extend -- this file is yours."""
import base64, json, os, socket, time, urllib.request
from pathlib import Path
from urllib.parse import urlparse


def _load_env():
    p = Path(__file__).parent / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

NAME = os.environ.get("BU_NAME", "default")
SOCK = f"/tmp/bu-{NAME}.sock"
# Кто шлёт скрипт: у каждого агента своя вкладка в демоне (daemon.py, _agent_tab).
# Без id (кроны, ручной запуск) — старая общая вкладка.
AGENT = next((os.environ[k] for k in ("BU_AGENT", "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "TMUX_PANE") if os.environ.get(k)), None)


_SKIP_COMM = {"timeout", "flock", "env", "nice", "setsid", "stdbuf", "ionice", "systemd-run"}
_SHELLS = {"bash", "sh", "dash", "zsh"}


def _owner():
    """Процесс-хозяин скрипта: "pid:starttime" первого предка, который не обёртка (browser-harness, bash -c, timeout…).
    Сессия Claude — процесс claude, крон — его скрипт (li_comments.py, daily.sh). Демон закрывает вкладки хозяина,
    когда тот умер (21.12: брошенные about:blank и LinkedIn в Chrome владельца)."""
    try:
        pid = os.getppid()
        for _ in range(12):
            if pid <= 1: return None
            stat = Path(f"/proc/{pid}/stat").read_text()
            comm, rest = stat[stat.index("(") + 1:stat.rindex(")")], stat.rsplit(")", 1)[1].split()
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            wrapper = any(Path(a.decode(errors="replace")).name in ("browser-harness", "tanya-harness", "owner-wrapper.sh") for a in argv[:2])
            if comm == "systemd": return None
            if not (comm in _SKIP_COMM or wrapper or (comm in _SHELLS and (len(argv) < 2 or argv[1].startswith(b"-")))):
                return f"{pid}:{rest[19]}"
            pid = int(rest[1])
    except Exception:
        return None


OWNER = _owner()
if not AGENT and OWNER and not os.isatty(0):
    # 21.12: кроны без id агента открывали new_tab на каждый open_url и бросали вкладки (LinkedIn, accountchooser,
    # about:blank) — теперь у процесса крона своя одна вкладка, демон закроет её после его смерти.
    try: AGENT = "proc-" + Path(f"/proc/{OWNER.split(':')[0]}/comm").read_text().strip() + "-" + OWNER.split(":")[0]
    except Exception: pass
ACTIVATE = os.environ.get("BU_ACTIVATE", "1") != "0"
INTERNAL = ("chrome://", "chrome-untrusted://", "devtools://", "chrome-extension://", "about:")


_GATE_AT = 0.0


def _night_gate():
    # 18.11: ночной предохранитель Chrome владельца (nightgate.py) и для скриптов, импортирующих helpers
    # напрямую мимо run.py. Решение раз в 30 мин на процесс: прогон, начатый ночью, не рвётся в 07:00.
    global _GATE_AT
    if time.time() - _GATE_AT < 1800: return
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).parent))
    import nightgate
    nightgate.check()
    _GATE_AT = time.time()


_LEASE_AT = 0.0
_LEASE_GONE = False   # finish_task() сняла аренду: дальнейшие вызовы этого процесса берут её заново


def _lease():
    # 26.11: аренда Chrome владельца на задачу (lease.py). Через обёртку browser-harness аренду уже взял
    # шелл (BH_LEASE_HELD=1, его PID держит её живой). Скрипт, импортирующий helpers напрямую, берёт/продлевает
    # её сам раз в 30 с вызовов; занято и не дождались — выход с кодом 75 до первой команды в Chrome.
    global _LEASE_AT
    if (os.environ.get("BH_LEASE_HELD") == "1" and not _LEASE_GONE) or time.time() - _LEASE_AT < 30: return
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).parent))
    import lease
    rc = lease.acquire(pid=0)
    if rc: raise SystemExit(rc)
    _LEASE_AT = time.time()


def _site_gate(req):
    # 28.11: в Chrome владельца агенты открывают только сайты с его входом (sitegate.py), остальное — браузеры Тани.
    m = req.get("method")
    url = (req.get("params") or {}).get("url") if m in ("Page.navigate", "Target.createTarget") else None
    if not url: return
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).parent))
    import sitegate
    sitegate.check(url)


# --- изолированные контексты (03.12.2026) ---
# Причина 20 пустых окон у владельца 03.12: агент создавал Target.createBrowserContext на каждый заход, а убрать
# их было некому — finish_task уводил только вкладку, демон про контексты не знал. Теперь каждый контекст,
# созданный через helpers, записывается (кто и когда), finish_task() агента закрывает свои, а любой следующий
# скрипт закрывает чужие брошенные старше BU_CTX_TTL (по умолчанию 2 ч). Постоянные контексты с id в
# ~/.local/state/*-ctx (mstinnova и т.п.) не трогаются. Запрета нет: контекст можно, бросить его — нельзя.
_CTX_FILE = Path.home() / ".local/state/browser-harness" / f"ctx-{NAME}.json"
_CTX_TTL = float(os.environ.get("BU_CTX_TTL", "7200"))
_CTX_SWEPT = False


def _ctx_load():
    try: return json.loads(_CTX_FILE.read_text())
    except Exception: return {}


def _ctx_save(d):
    try:
        _CTX_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CTX_FILE.with_suffix(".tmp"); tmp.write_text(json.dumps(d)); tmp.replace(_CTX_FILE)
    except Exception: pass


def _ctx_protected():
    out = set()
    for f in (Path.home() / ".local/state").glob("*-ctx"):
        try: out.add(f.read_text().strip())
        except Exception: pass
    return out


def _ctx_dispose(ids):
    d = _ctx_load(); keep = _ctx_protected(); n = 0
    for c in ids:
        if c in keep: continue
        try: _send({"method": "Target.disposeBrowserContext", "params": {"browserContextId": c}, "session_id": None}); n += 1
        except Exception: pass
        d.pop(c, None)
    _ctx_save(d)
    return n


def _ctx_sweep():
    """Раз на процесс: закрыть брошенные контексты других агентов старше _CTX_TTL."""
    global _CTX_SWEPT
    if _CTX_SWEPT: return
    _CTX_SWEPT = True
    d = _ctx_load(); now = time.time()
    old = [c for c, v in d.items() if v.get("agent") != AGENT and now - v.get("at", now) > _CTX_TTL]
    if old: _ctx_dispose(old)


def _send(req):
    _night_gate()
    _site_gate(req)
    _lease()
    if AGENT: req = {**req, "agent": AGENT}
    if OWNER: req = {**req, "owner": OWNER}
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(float(os.environ.get("BU_CALL_TIMEOUT", "60")) + 30)  # демон сам режет вызов на BU_CALL_TIMEOUT
    s.connect(SOCK)
    s.sendall((json.dumps(req) + "\n").encode())
    data = b""
    while not data.endswith(b"\n"):
        chunk = s.recv(1 << 20)
        if not chunk: break
        data += chunk
    s.close()
    r = json.loads(data)
    if "error" in r: raise RuntimeError(r["error"])
    return r


def cdp(method, session_id=None, **params):
    """Raw CDP. cdp('Page.navigate', url='...'), cdp('DOM.getDocument', depth=-1)."""
    if method == "Target.createBrowserContext": _ctx_sweep()
    r = _send({"method": method, "params": params, "session_id": session_id}).get("result", {})
    if method == "Target.createBrowserContext" and r.get("browserContextId"):
        d = _ctx_load(); d[r["browserContextId"]] = {"agent": AGENT, "at": time.time()}; _ctx_save(d)
    elif method == "Target.disposeBrowserContext":
        d = _ctx_load(); d.pop(params.get("browserContextId"), None); _ctx_save(d)
    return r


def drain_events():  return _send({"meta": "drain_events"})["events"]


# --- navigation / page ---
def goto(url):
    # Page.navigate висит, пока открыт диалог beforeunload («уйти без сохранения?» — LinkedIn admin/edit
    # и любые формы). Агент уходит со страницы намеренно, поэтому такой диалог принимаем сами.
    import threading
    _site_gate({"method": "Page.navigate", "params": {"url": url}})   # до потока: SystemExit из потока не долетает
    res = {}
    def nav():
        try: res["r"] = cdp("Page.navigate", url=url)
        except Exception as e: res["e"] = e
    th = threading.Thread(target=nav, daemon=True); th.start(); th.join(2)
    if th.is_alive():
        try: cdp("Page.handleJavaScriptDialog", accept=True)
        except Exception: pass
        th.join(float(os.environ.get("BU_CALL_TIMEOUT", "60")))
    if "e" in res: raise res["e"]
    r = res.get("r", {})
    d = (Path(__file__).parent / "domain-skills" / (urlparse(url).hostname or "").removeprefix("www.").split(".")[0])
    return {**r, "domain_skills": sorted(p.name for p in d.rglob("*.md"))[:10]} if d.is_dir() else r

def page_info():
    """{url, title, w, h, sx, sy, pw, ph} — viewport + scroll + page size.

    If a native dialog (alert/confirm/prompt/beforeunload) is open, returns
    {dialog: {type, message, ...}} instead — the page's JS thread is frozen
    until the dialog is handled (see interaction-skills/dialogs.md)."""
    dialog = _send({"meta": "pending_dialog"}).get("dialog")
    if dialog:
        return {"dialog": dialog}
    r = cdp("Runtime.evaluate",
            expression="JSON.stringify({url:location.href,title:document.title,w:innerWidth,h:innerHeight,sx:scrollX,sy:scrollY,pw:document.documentElement.scrollWidth,ph:document.documentElement.scrollHeight})",
            returnByValue=True)
    return json.loads(r["result"]["value"])

# --- input ---
def click(x, y, button="left", clicks=1):
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button=button, clickCount=clicks)
    cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button=button, clickCount=clicks)

def type_text(text):
    cdp("Input.insertText", text=text)

_KEYS = {  # key → (windowsVirtualKeyCode, code, text)
    "Enter": (13, "Enter", "\r"), "Tab": (9, "Tab", "\t"), "Backspace": (8, "Backspace", ""),
    "Escape": (27, "Escape", ""), "Delete": (46, "Delete", ""), " ": (32, "Space", " "),
    "ArrowLeft": (37, "ArrowLeft", ""), "ArrowUp": (38, "ArrowUp", ""),
    "ArrowRight": (39, "ArrowRight", ""), "ArrowDown": (40, "ArrowDown", ""),
    "Home": (36, "Home", ""), "End": (35, "End", ""),
    "PageUp": (33, "PageUp", ""), "PageDown": (34, "PageDown", ""),
}
def press_key(key, modifiers=0):
    """Modifiers bitfield: 1=Alt, 2=Ctrl, 4=Meta(Cmd), 8=Shift.
    Special keys (Enter, Tab, Arrow*, Backspace, etc.) carry their virtual key codes
    so listeners checking e.keyCode / e.key all fire."""
    vk, code, text = _KEYS.get(key, (ord(key[0]) if len(key) == 1 else 0, key, key if len(key) == 1 else ""))
    base = {"key": key, "code": code, "modifiers": modifiers, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    cdp("Input.dispatchKeyEvent", type="keyDown", **base, **({"text": text} if text else {}))
    if text and len(text) == 1:
        cdp("Input.dispatchKeyEvent", type="char", text=text, **{k: v for k, v in base.items() if k != "text"})
    cdp("Input.dispatchKeyEvent", type="keyUp", **base)

def scroll(x, y, dy=-300, dx=0):
    cdp("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=dx, deltaY=dy)


# --- visual ---
def screenshot(path="/tmp/shot.png", full=False):
    r = cdp("Page.captureScreenshot", format="png", captureBeyondViewport=full)
    open(path, "wb").write(base64.b64decode(r["data"]))
    return path


# --- tabs ---
def list_tabs(include_chrome=True):
    out = []
    for t in cdp("Target.getTargets")["targetInfos"]:
        if t["type"] != "page": continue
        url = t.get("url", "")
        if not include_chrome and url.startswith(INTERNAL): continue
        out.append({"targetId": t["targetId"], "title": t.get("title", ""), "url": url})
    return out

def current_tab():
    tid = _send({"meta": "target"}).get("target_id") if AGENT else None
    t = (cdp("Target.getTargetInfo", targetId=tid) if tid else cdp("Target.getTargetInfo")).get("targetInfo", {})
    return {"targetId": t.get("targetId"), "url": t.get("url", ""), "title": t.get("title", "")}

def _mark_tab():
    """Prepend 🟢 to tab title so the user can see which tab the agent controls."""
    try: cdp("Runtime.evaluate", expression="if(!document.title.startsWith('\U0001F7E2'))document.title='\U0001F7E2 '+document.title")
    except Exception: pass

def switch_tab(target_id):
    # Unmark old tab
    try: cdp("Runtime.evaluate", expression="if(document.title.startsWith('\U0001F7E2 '))document.title=document.title.slice(2)")
    except Exception: pass
    if ACTIVATE: cdp("Target.activateTarget", targetId=target_id)
    sid = cdp("Target.attachToTarget", targetId=target_id, flatten=True)["sessionId"]
    _send({"meta": "set_session", "session_id": sid, "target_id": target_id})
    _mark_tab()
    return sid

def new_tab(url="about:blank"):
    # Always create blank, then goto: passing url to createTarget races with
    # attach, so the brief about:blank is "complete" by the time the caller
    # polls and wait_for_load() returns before navigation actually starts.
    _site_gate({"method": "Page.navigate", "params": {"url": url}})   # 28.11: до пустой вкладки
    tid = cdp("Target.createTarget", url="about:blank")["targetId"]
    switch_tab(tid)
    if url != "about:blank":
        goto(url)
    return tid

def background_tab(url="about:blank"):
    """Open and attach to a new tab WITHOUT stealing focus from the user.

    The tab is created and navigated invisibly — Chrome never brings it to the front.
    Daemon session switches to this tab so all helpers (goto, js, screenshot, …) work normally.
    Returns (target_id, session_id).

    Typical pattern:
        saved = current_tab()
        tid, sid = background_tab("https://example.com")
        wait_for_load()
        data = js("document.body.innerText")
        close_tab(tid)
        switch_tab(saved["targetId"])   # restore user's visible tab
    """
    _site_gate({"method": "Page.navigate", "params": {"url": url}})   # 28.11: до пустой вкладки
    tid = cdp("Target.createTarget", url="about:blank")["targetId"]
    sid = cdp("Target.attachToTarget", targetId=tid, flatten=True)["sessionId"]
    _send({"meta": "set_session", "session_id": sid, "target_id": tid})
    if url != "about:blank":
        goto(url)
    return tid, sid

def close_tab(target_id):
    """Close a tab by target ID. Своя вкладка (открыта через демон: new_tab/background_tab/своя вкладка агента)
    закрывается всегда; чужую вкладку на Chrome владельца демон закрыть не даст (06.12) — RuntimeError."""
    cdp("Target.closeTarget", targetId=target_id)

def ensure_real_tab():
    """Switch to a real user tab if current is chrome:// / internal / stale.
    У агента (AGENT) своя вкладка — остаётся в ней, чужие не трогает."""
    if AGENT:
        return current_tab()
    tabs = list_tabs(include_chrome=False)
    if not tabs:
        return None
    try:
        cur = current_tab()
        if cur["url"] and not cur["url"].startswith(INTERNAL):
            return cur
    except Exception:
        pass
    switch_tab(tabs[0]["targetId"])
    return tabs[0]

def open_url(url, match=None, reload=False):
    """Открыть страницу как человек: если своя вкладка уже на ней — НИЧЕГО не грузить.
    match — подстрока URL, по которой страница считается «той же» (по умолчанию url без #/хвостового /).
    Агенту (AGENT) не нужны new_tab/close_tab на каждый скрипт: демон держит ему одну фоновую вкладку
    между скриптами. Без AGENT (кроны) — новая вкладка, чтобы не затереть активную вкладку пользователя."""
    if not AGENT:
        new_tab(url); wait_for_load(); return {"reused": False, "url": url}
    cur = current_tab().get("url", "")
    key = match or url.split("#")[0].rstrip("/")
    if not reload and cur and key in cur:
        return {"reused": True, "url": cur}
    goto(url); wait_for_load()
    return {"reused": False, "url": url}

def fill_saved_password(selector='input[type="password"]', pick=1):
    """Подставить в поле пароль, сохранённый в Chrome владельца (закон владельца 13.11.2026: «пароли сохранены
    в гугле — подставляй сам», для всех агентов). Как человек: настоящий клик в поле → Chrome показывает свою
    подсказку (логин •••) → XTest-клавиши Down×pick + Tab выбирают её (Tab безопасен: без подсказки форма не уйдёт).
    Текст пароля агент не видит и не печатает; менеджер паролей Chrome для скриптов закрыт (daemon.py, аудит 05.11) —
    это единственный разрешённый путь. pick — номер строки подсказки, если у сайта несколько логинов.
    Вкладка на миг выходит на передний план. True — поле заполнилось. Только Chrome владельца на этой машине (X :0);
    в Chrome Тани на claw не работает. Форму дальше отправляет агент сам."""
    import subprocess
    sel = json.dumps(selector)
    r = js(f"(()=>{{const i=document.querySelector({sel});if(!i)return null;i.scrollIntoView({{block:'center'}});"
           f"i.blur();const b=i.getBoundingClientRect();return [b.x+Math.min(40,b.width/3),b.y+b.height/2,i.value.length]}})()")
    if not r:
        raise RuntimeError(f"fill_saved_password: нет поля {selector}")
    if r[2]:
        return True
    cdp("Target.activateTarget", targetId=current_tab()["targetId"])
    try: cdp("Page.bringToFront")
    except Exception: pass
    time.sleep(0.8)
    click(r[0], r[1]); time.sleep(1.2)
    try:
        p = subprocess.run(["/usr/bin/python3", str(Path(__file__).parent / "xkeys.py"),
                            *(["Down"] * max(1, pick)), "Tab"], timeout=20)
        if p.returncode:
            return False
    except Exception as e:
        print("fill_saved_password:", e); return False
    time.sleep(0.8)
    return bool(js(f"(document.querySelector({sel})||{{}}).value?.length||0"))

def human_pause(lo=0.8, hi=2.5):
    """Случайная пауза между действиями, чтобы ритм был человеческим."""
    import random; time.sleep(random.uniform(lo, hi))

def finish_task():
    """Конец ЗАДАЧИ (не скрипта): закрыть свои вкладки и снять аренду Chrome владельца (lease.py) — следующая
    задача в очереди заходит сразу. 21.12: раньше своя вкладка оставалась пустой about:blank до 30 мин, а вкладки
    на сайтах с входом владельца (LinkedIn, Google) — навсегда; владелец: «прибирать за собой». Демон закрывает
    вкладку агента и всё, что агент открыл через него (new_tab, всплывашки); «👉» и банк остаются владельцу,
    чужие вкладки (switch_tab на вкладку владельца) только отцепляются."""
    handoff = False
    try:
        if not AGENT: return
        try:
            if (js("document.title") or "").lstrip().startswith("\U0001F449"):
                handoff = True
                return  # вкладка-передача владельцу («👉 …»): форма ждёт его капчу/клик, не выгружать
        except Exception:
            pass
        goto("about:blank")
        try:
            _send({"meta": "release"})
        except Exception:
            # демон без «release» (до перезапуска): закрыть хотя бы текущую свою вкладку — чужую он закрыть не даст
            try: close_tab(current_tab()["targetId"])
            except Exception: pass
    finally:
        try:
            mine = [c for c, v in _ctx_load().items() if AGENT and v.get("agent") == AGENT]
            if mine and not handoff: _ctx_dispose(mine)   # свои изолированные контексты (и их окна) — вместе с задачей
        except Exception: pass
        _lease_release()


def _lease_release():
    global _LEASE_AT, _LEASE_GONE
    try:
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).parent))
        import lease
        lease.release(why="finish_task")
        _LEASE_AT, _LEASE_GONE = 0.0, True
    except Exception as e:
        print("finish_task: аренду не снял:", e)

def iframe_target(url_substr):
    """First iframe target whose URL contains `url_substr`. Use with js(..., target_id=...)."""
    for t in cdp("Target.getTargets")["targetInfos"]:
        if t["type"] == "iframe" and url_substr in t.get("url", ""):
            return t["targetId"]
    return None


# --- utility ---
def wait(seconds=1.0):
    time.sleep(seconds)

def wait_for_load(timeout=15.0):
    """Poll document.readyState == 'complete' or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if js("document.readyState") == "complete": return True
        time.sleep(0.3)
    return False

def js(expression, target_id=None):
    """Run JS in the attached tab (default) or inside an iframe target (via iframe_target())."""
    sid = cdp("Target.attachToTarget", targetId=target_id, flatten=True)["sessionId"] if target_id else None
    r = cdp("Runtime.evaluate", session_id=sid, expression=expression, returnByValue=True, awaitPromise=True)
    return r.get("result", {}).get("value")


# --- hung tabs (06.11.2026) ---
# Рендерер фоновой вкладки Chrome владельца иногда умирает: диалога нет, Target.* отвечает, а любой
# Runtime.* молчит все 60 с демона. Свою агентскую вкладку демон закрывает сам; чужую вкладку, к которой
# скрипт цепляется по target_id (WhatsApp Web, Ads Manager в контексте mstinnova), — нет. Сторожа на
# таймерах падали каждый проход. Лечение одно для всех: закрыть вкладку, открыть новую с тем же URL
# в том же browser context — cookie/сессия сайта живут в контексте, перелогин не нужен.
def tab_alive(target_id=None, timeout=10.0):
    """True, если рендерер вкладки ответил на Runtime.evaluate за timeout с (по умолчанию 10, не 60 демона)."""
    import threading
    res = {}
    def probe():
        try:
            sid = cdp("Target.attachToTarget", targetId=target_id, flatten=True)["sessionId"] if target_id else None
            res["r"] = cdp("Runtime.evaluate", session_id=sid, expression="1", returnByValue=True)
        except Exception as e:
            res["e"] = e
    th = threading.Thread(target=probe, daemon=True); th.start(); th.join(timeout)
    return "r" in res

def heal_tab(target_id, url=None, background=True, **create):
    """Закрыть зависшую вкладку и открыть новую (тот же URL, тот же browser context). Возвращает новый targetId.
    url — чем заменить (по умолчанию URL старой); create — доп. параметры Target.createTarget
    (newWindow, left, top, width, height)."""
    info = cdp("Target.getTargetInfo", targetId=target_id).get("targetInfo", {})
    ctx = info.get("browserContextId")
    params = {"url": url or info.get("url") or "about:blank", "background": background, **create}
    if ctx and ctx in cdp("Target.getBrowserContexts").get("browserContextIds", []):
        params["browserContextId"] = ctx  # контекст по умолчанию в этом списке не значится — его id не передаём
    try: cdp("Target.closeTarget", targetId=target_id)
    except Exception as e:
        # 06.12: чужую вкладку на Chrome владельца демон не закрывает. Вторую рядом не открываем
        # (вторая web.telegram.org разлогинивает владельца) — пусть решает вызвавший.
        if "открытые через демон" in str(e): raise RuntimeError(f"heal_tab: {e}") from None
    return cdp("Target.createTarget", **params)["targetId"]

def live_tab(match, timeout=10.0, url=None, **create):
    """targetId чужой вкладки, чей URL содержит match, с живым рендерером: зависшую закрывает и открывает
    заново (heal_tab, свежей странице нужно время загрузиться). None — такой вкладки нет."""
    for t in list_tabs():
        if match in t.get("url", ""):
            return t["targetId"] if tab_alive(t["targetId"], timeout) else heal_tab(t["targetId"], url=url, **create)
    return None


# --- Meta Graph: токен и чтение (26.11.2026) ---
# Владелец 26.11: «постоянно у меня на компе открываются ads-менеджеры… скрытые в фоне… перехватывает мне управление».
# Скрипты и агенты открывали Ads Manager ради window.__accessToken и оставляли вкладку/окно висеть (при обрыве по
# таймауту finally не срабатывал). Теперь Ads Manager открывается только здесь: на секунды, в своей фоновой вкладке,
# с закрытием в finally и на SIGTERM; брошенную вкладку агента через 2 мин закроет демон (daemon.ADS_IDLE).
# Graph читается только ИЗНУТРИ страницы: токен Ads Manager привязан к сессии браузера, запрос из Python с ним
# Graph отвергает («Invalid request», проба 26.11 23:14). Токен на диск, в лог и в вывод не пишется. Только GET.
ADS_MANAGER_URL = "https://adsmanager.facebook.com/adsmanager/manage/campaigns"
GRAPH_VERSION = "v23.0"
_TOKEN_RX = __import__("re").compile(r"EAA[A-Za-z0-9]{20,}")
_OFFSCREEN = {"newWindow": True, "left": 4428, "top": 1365, "width": 1280, "height": 1000}


def _scrub(s):
    return _TOKEN_RX.sub("EAA…", __import__("re").sub(r"access_token=[^&\"\\\s]+", "access_token=X", str(s)))


def _graph_path_ok(path, params):
    p = str(path).lstrip("/")
    low = p.lower()
    if low.startswith(("http:", "https:")) or "method=" in low or "access_token" in low \
            or low.split("?")[0].rstrip("/").split("/")[-1] in ("batch", "") \
            or str(params.pop("method", "get")).lower() != "get":
        raise ValueError("meta_graph: только GET по относительному пути, без method=, /batch и access_token")
    return p


class meta_ads_tab:
    """Ads Manager на секунды: `with meta_ads_tab(act=..., context=...) as m:` → m.get(path, **params) читает Graph
    изнутри страницы (GET, токен остаётся во вкладке), m.sid/m.tid — для своего JS. Вкладка закрывается на выходе
    из with, на исключении и на SIGTERM; после закрытия ждём, пока Chrome её уберёт.
    act / business_id — какой кабинет открыть (без act Ads Manager сам уходит на последний кабинет — лучше передать);
    url — свой адрес Ads Manager целиком; context — browserContextId (контекст mstinnova: ~/.local/state/fb-mstinnova-ctx;
    у отдельного контекста нет окна владельца, вкладка открывается окном за краем экрана)."""

    def __init__(self, act=None, business_id=None, url=None, context=None, timeout=40.0, version=None, gap=1.6):
        from urllib.parse import urlencode
        q = {k: v for k, v in (("act", str(act).removeprefix("act_") if act else None), ("business_id", business_id)) if v}
        self.url = url or (ADS_MANAGER_URL + (("?" + urlencode(q)) if q else ""))
        self.context, self.timeout, self.version, self.gap = context, timeout, version or GRAPH_VERSION, gap
        self.tid = self.sid = None
        self._last = 0.0

    def __enter__(self):
        import signal, threading
        self._old_term = None
        if threading.current_thread() is threading.main_thread():
            def _term(*_): raise SystemExit(143)  # kill/timeout → finally закроет вкладку
            self._old_term = signal.signal(signal.SIGTERM, _term)
        try:
            params = {"url": "about:blank", "background": True}
            if self.context:
                params.update(browserContextId=self.context, **_OFFSCREEN)
            self.tid = cdp("Target.createTarget", **params)["targetId"]
            self.sid = cdp("Target.attachToTarget", targetId=self.tid, flatten=True)["sessionId"]
            try: cdp("Runtime.runIfWaitingForDebugger", session_id=self.sid)  # новая цель может стартовать на паузе
            except Exception: pass
            cdp("Page.navigate", session_id=self.sid, url=self.url)
            deadline = time.time() + self.timeout
            while time.time() < deadline:
                time.sleep(1.0)
                if self._eval("!!window.__accessToken"): return self
            where = self._eval("location.origin+location.pathname") or "?"
            raise RuntimeError(f"meta_ads_tab: нет window.__accessToken за {self.timeout:.0f} с (страница {where}) — "
                               "вход в Facebook слетел или Ads Manager не загрузился")
        except BaseException:
            self.close(); self._restore(); raise

    def __exit__(self, *exc):
        self.close(); self._restore()
        return False

    def _restore(self):
        if self._old_term is not None:
            import signal
            signal.signal(signal.SIGTERM, self._old_term); self._old_term = None

    def _eval(self, expr, await_promise=False):
        try:
            return cdp("Runtime.evaluate", session_id=self.sid, expression=expr, returnByValue=True,
                       awaitPromise=await_promise).get("result", {}).get("value")
        except Exception:
            return None

    def close(self):
        if not self.tid: return
        tid, self.tid = self.tid, None
        try: cdp("Target.closeTarget", targetId=tid)
        except Exception: pass
        for _ in range(20):  # closeTarget асинхронный: дождаться, пока вкладка уйдёт из списка
            try:
                if not any(t["targetId"] == tid for t in cdp("Target.getTargets")["targetInfos"]): return
            except Exception: return
            time.sleep(0.15)

    def token(self):
        """Токен со страницы (строка). Печатать и сохранять нельзя."""
        return self._eval("window.__accessToken||null")

    def get(self, path, **params):
        """GET к Graph изнутри вкладки: m.get("act_123/campaigns", fields="name,status", limit=50) → dict.
        Ошибка Graph приходит как {"error": {...}}; токен в ссылках paging вычищен."""
        p = _graph_path_ok(path, params)
        w = self._last + self.gap - time.time()
        if w > 0: time.sleep(w)
        self._last = time.time()
        from urllib.parse import urlencode
        q = urlencode({k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items()})
        rel = f"{self.version}/{p}" + (("&" if "?" in p else "?") + q if q else "")
        expr = ("(async()=>{const u='https://graph.facebook.com/'+%s;const r=await fetch(u+(u.includes('?')?'&':'?')+"
                "'access_token='+encodeURIComponent(window.__accessToken),{method:'GET',credentials:'include'});"
                "return await r.text()})()") % json.dumps(rel)
        raw = self._eval(expr, await_promise=True)
        if raw is None:
            raise RuntimeError(f"meta_ads_tab.get {p.split('?')[0]}: страница не ответила")
        return json.loads(__import__("re").sub(r'access_token=[^&"\\]+', "access_token=X", raw))


def meta_graph_token(act=None, business_id=None, context=None, timeout=40.0):
    """Токен Meta (window.__accessToken страницы Ads Manager). Вкладка открывается на секунды и закрывается до
    возврата. Внимание: из Python с этим токеном Graph не читается (он привязан к сессии браузера) — для чтения
    бери meta_graph() или `with meta_ads_tab(...) as m: m.get(...)`. Значение не печатать и не сохранять."""
    with meta_ads_tab(act=act, business_id=business_id, context=context, timeout=timeout) as m:
        tok = m.token()
    if not tok:
        raise RuntimeError("meta_graph_token: токен пропал со страницы")
    return tok


def meta_graph(path, act=None, business_id=None, context=None, **params):
    """Один GET к Graph: открыть Ads Manager на секунды, прочитать, закрыть. Несколько запросов — одним
    `with meta_ads_tab(...) as m:` (одна вкладка на все)."""
    with meta_ads_tab(act=act, business_id=business_id, context=context) as m:
        return m.get(path, **params)


_KC = {"Enter": 13, "Tab": 9, "Escape": 27, "Backspace": 8, " ": 32, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39, "ArrowDown": 40}


def dispatch_key(selector, key="Enter", event="keypress"):
    """Dispatch a DOM KeyboardEvent on the matched element.

    Use this when a site reacts to synthetic DOM key events on an element more reliably
    than to raw CDP input events.
    """
    kc = _KC.get(key, ord(key) if len(key) == 1 else 0)
    js(
        f"(()=>{{const e=document.querySelector({json.dumps(selector)});if(e){{e.focus();e.dispatchEvent(new KeyboardEvent({json.dumps(event)},{{key:{json.dumps(key)},code:{json.dumps(key)},keyCode:{kc},which:{kc},bubbles:true}}));}}}})()"
    )

def upload_file(selector, path):
    """Set files on a file input via CDP DOM.setFileInputFiles. `path` is an absolute filepath (use tempfile.mkstemp if needed)."""
    doc = cdp("DOM.getDocument", depth=-1)
    nid = cdp("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=selector)["nodeId"]
    if not nid: raise RuntimeError(f"no element for {selector}")
    cdp("DOM.setFileInputFiles", files=[path] if isinstance(path, str) else list(path), nodeId=nid)

_DL_HOOK = r"""(()=>{if(window.__bhDl)return 'ok';const st=window.__bhDl={items:[]};
const grab=(href,name)=>{const rec={href,name,state:'pending'};st.items.push(rec);
 fetch(href,{credentials:'include'}).then(async r=>{if(!r.ok)throw new Error('HTTP '+r.status);
  if(!rec.name){const cd=r.headers.get('content-disposition')||'';const m=cd.match(/filename\*?=(?:UTF-8'')?"?([^";]+)/i);
   rec.name=m?decodeURIComponent(m[1]):decodeURIComponent(new URL(r.url).pathname.split('/').pop()||'download');}
  const b=await r.blob();const fr=new FileReader();fr.onload=()=>{rec.data=String(fr.result).split(',')[1]||'';rec.state='done'};
  fr.onerror=()=>{rec.state='error';rec.err='read'};fr.readAsDataURL(b);}).catch(e=>{rec.state='error';rec.err=String(e)});};
const isFile=a=>a.hasAttribute('download')||/^(blob|data):/.test(a.href);
const orig=HTMLAnchorElement.prototype.click;
HTMLAnchorElement.prototype.click=function(){if(isFile(this)){grab(this.href,this.getAttribute('download')||'');return}return orig.call(this)};
document.addEventListener('click',e=>{const a=e.composedPath().find(n=>n.tagName==='A');
 if(a&&isFile(a)){e.preventDefault();e.stopImmediatePropagation();grab(a.href,a.getAttribute('download')||'')}},true);
return 'installed'})()"""


def _dl_dir(dest_dir):
    import tempfile
    d = dest_dir or os.path.join(tempfile.gettempdir(), "bh-downloads", (AGENT or "manual")[:12])
    os.makedirs(d, exist_ok=True)
    return d


def _dl_save(dest_dir, name, b64):
    name = os.path.basename(name or "download") or "download"
    root, ext = os.path.splitext(name); path = os.path.join(dest_dir, name); i = 1
    while os.path.exists(path): path = os.path.join(dest_dir, f"{root} ({i}){ext}"); i += 1
    with open(path, "wb") as f: f.write(base64.b64decode(b64))
    return path


def download(trigger, dest_dir=None, timeout=120.0):
    """Скачать файл, который страница отдаёт ссылкой (<a download>, blob:, data:), в dest_dir.
    trigger — функция-клик (click/js). Хук на странице перехватывает ссылку и берёт байты fetch'ем с куками
    страницы; менеджер загрузок Chrome не участвует. Возвращает путь к файлу.
    Browser/Page.setDownloadBehavior на Chrome владельца демон отклоняет: любой такой вызов до перезапуска
    Chrome ломает «Открыть»/«Показать в папке» у ВСЕХ загрузок владельца (подмена делегата DevTools).
    Файл по прямому URL — fetch_file(url). Серверная выдача через POST-форму сюда не попадёт: бери агентский Chrome."""
    dest_dir = _dl_dir(dest_dir)
    js(_DL_HOOK)
    seen = js("window.__bhDl.items.length") or 0
    trigger()
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = js(f"(()=>{{const r=window.__bhDl&&window.__bhDl.items[{seen}];return r?JSON.stringify({{s:r.state,n:r.name,e:r.err||''}}):''}})()")
        if st:
            r = json.loads(st)
            if r["s"] == "error": raise RuntimeError(f"download failed: {r['e']}")
            if r["s"] == "done":
                b64 = js(f"(()=>{{const r=window.__bhDl.items[{seen}];const d=r.data;r.data='';return d}})()")
                return _dl_save(dest_dir, r["n"], b64)
        time.sleep(0.5)
    raise TimeoutError(f"no file link was clicked within {timeout:.0f}s — check the trigger or use fetch_file(url)")


def fetch_file(url, dest_dir=None, name=None):
    """Скачать URL fetch'ем изнутри текущей страницы (куки и сессия сайта) в dest_dir. Возвращает путь."""
    dest_dir = _dl_dir(dest_dir)
    r = js("fetch(%s,{credentials:'include'}).then(async r=>{if(!r.ok)throw new Error('HTTP '+r.status);"
           "const cd=r.headers.get('content-disposition')||'';const m=cd.match(/filename\\*?=(?:UTF-8'')?\"?([^\";]+)/i);"
           "const b=await r.blob();return await new Promise(res=>{const f=new FileReader();"
           "f.onload=()=>res(JSON.stringify({n:m?decodeURIComponent(m[1]):'',d:String(f.result).split(',')[1]||''}));f.readAsDataURL(b)})})" % json.dumps(url))
    if not r: raise RuntimeError(f"fetch_file failed for {url}")
    r = json.loads(r)
    return _dl_save(dest_dir, name or r["n"] or url.split("?")[0].rstrip("/").split("/")[-1], r["d"])


def http_get(url, headers=None, timeout=20.0):
    """Pure HTTP — no browser. Use for static pages / APIs. Wrap in ThreadPoolExecutor for bulk."""
    import urllib.request, gzip
    h = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}
    if headers: h.update(headers)
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip": data = gzip.decompress(data)
        return data.decode()


# --- человеческие действия (04.12.2026, «он должен водить мышкой, он должен подтупливать») ---
# human_click / human_fill / human_type / human_scroll / human_idle / human_wait_page — см. human.py.
try:
    import sys as _sys_h
    if str(Path(__file__).parent) not in _sys_h.path:
        _sys_h.path.insert(0, str(Path(__file__).parent))
    from human import *  # noqa: F401,F403
except Exception as _e_h:  # помощник не должен ронять харнесс
    print("helpers: human.py не загрузился:", _e_h)
