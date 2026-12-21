"""CDP WS holder + Unix socket relay. One daemon per BU_NAME."""
import asyncio, json, os, re, signal, socket, sys, time, urllib.parse, urllib.request
from collections import deque
from pathlib import Path
try:
    sys.path.insert(0, str(Path(__file__).parent)); from sitegate import owner_site as _owner_site
except Exception:
    def _owner_site(url): return False

from cdp_use.client import CDPClient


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
LOG = f"/tmp/bu-{NAME}.log"
PID = f"/tmp/bu-{NAME}.pid"
BUF = 500
# Своя вкладка на агента (BU_AGENT): параллельные агенты не уводят друг у друга текущую
# вкладку между скриптами. BU_AGENT_WINDOW=1 — каждому агенту отдельное окно (невидимый
# Chrome Тани: активная вкладка в каждом окне, рендер не замораживается). Иначе — фоновая
# вкладка, окно владельца не дёргается. Вкладки простоявших агентов закрываются через AGENT_IDLE.
AGENT_WINDOW = os.environ.get("BU_AGENT_WINDOW") == "1"
AGENT_IDLE = int(os.environ.get("BU_AGENT_IDLE", "1800"))
# Потолок на один CDP-вызов. Без него вкладка с зависшим рендерером (FB messenger на 5 ГБ,
# 28.09) вешала клиента навсегда, а тот держал flock очереди tanya-harness.
CALL_TIMEOUT = float(os.environ.get("BU_CALL_TIMEOUT", "60"))
# Страж вкладок (не для Chrome владельца): страниц больше BU_TAB_LIMIT → закрыть пустые about:blank,
# к которым никто не подключён (сироты умерших демонов). Chrome робота NetworkHub :9241, 24.10.2026:
# 175 пустых вкладок, 188 рендереров, ~33 ГБ RAM. 0 — выключить.
TAB_LIMIT = int(os.environ.get("BU_TAB_LIMIT", "10"))
# Вкладки агентов на Ads Manager (26.11.2026, владелец: «постоянно у меня на компе открываются ads-менеджеры…
# скрытые в фоне… перехватывает мне управление»). Агенты и кроны открывали Ads Manager ради window.__accessToken и
# бросали вкладку/окно (при обрыве по таймауту finally не срабатывал, окно act=371009407 висело с 20.11). Вкладку,
# созданную через этот демон (своя вкладка агента или Target.createTarget любого скрипта, в любом browser context,
# включая mstinnova), которая стоит на Ads Manager и к которой не обращались BU_ADS_IDLE с (120), демон закрывает сам.
# Вкладки владельца (демон их не создавал) и вкладки-передачи «👉» не трогаются. 0 — выключить.
# Ads Manager на секунды — helpers.meta_ads_tab() / meta_graph() / meta_graph_token().
ADS_IDLE = int(os.environ.get("BU_ADS_IDLE", "120"))
ADS_RX = re.compile(r"^https?://(adsmanager\.facebook\.com/|(business|www)\.facebook\.com/adsmanager)", re.I)
SWEEP_EVERY = float(os.environ.get("BU_SWEEP_EVERY", "15"))
# Уборка своих вкладок по простою (21.12.2026, владелец: «опять вижу кучу брошенных открытыми вкладок… неплохо было бы
# прибирать за собой»). В его Chrome висели вкладки агентов: 3× linkedin.com/404, 3× чужие recent-activity, пост,
# 2× accounts.google.com accountchooser, about:blank. Причина: _is_handoff считал вкладку на любом сайте из
# sitegate.OWNER_LOGIN_SITES (Google, LinkedIn, Facebook…) «его» и при простое агента оставлял навсегда, а вкладки
# из new_tab()/Target.createTarget, на которых агент уже не стоит, не закрывал никто (кроме Ads Manager).
# Теперь любая вкладка из self.created (её создал демон), к которой не обращались BU_TAB_IDLE с (600), закрывается.
# Не закрываются: «👉» (передача владельцу); банк и деньги (MONEY_RX) — владелец мог войти во вкладке агента
# (02.12, RBC); вкладка на сайте с его входом, на которую он смотрит прямо сейчас (document.visibilityState
# == "visible"), — до следующего круга. Вкладки владельца (не из self.created) демон не закрывает никогда.
HANDOFF = lambda title: (title or "").lstrip("\U0001F7E2 ").startswith("\U0001F449")   # «🟢 » ставит сам демон
# Список своих вкладок хранится в STATE/created-<имя>.json: после перезапуска демона брошенное прошлым тоже убирается.
TAB_IDLE = int(os.environ.get("BU_TAB_IDLE", "600"))
# Пустая about:blank, созданная через демон, живёт без обращений не дольше BU_BLANK_IDLE с (120; 21.12, владелец 13:34:
# «кто-то параллельно с работой открывает пустую вкладку About Blank… бросает, потом она просто болтается»).
# Процесс-хозяин (helpers шлёт pid: сессия Claude, скрипт крона) умер — его вкладки закрываются на ближайшем круге.
BLANK_IDLE = int(os.environ.get("BU_BLANK_IDLE", "120"))
MONEY_RX = re.compile(r"(^|\.)(royalbank\.com|rbcroyalbank\.com|rbc\.com|wealthsimple\.com|stripe\.com|paypal\.com|"
                      r"zen\.com|wise\.com|airwallex\.com|interac\.ca|cra-arc\.gc\.ca|canada\.ca)$", re.I)
STATE = Path(os.environ.get("BU_STATE_DIR") or Path.home() / ".local/state/browser-harness")
# Закрывать вкладки демон может только свои (06.12.2026). Агент сделал switch_tab на вкладку владельца
# web.telegram.org/k/, Page.captureScreenshot завис на 60 с, и ветка таймаута закрыла её — вместе с входом в Telegram.
# Правило одно на все пути (таймаут, простой агента, выход демона, Ads Manager, страж вкладок): закрывается только
# вкладка из self.created — её создал этот демон (своя вкладка агента, Target.createTarget через демон, всплывающее
# окно из такой вкладки). Чужую вкладку демон только отцепляет (Target.detachFromTarget своей сессии) и забывает.
# Единственное место с Target.closeTarget в демоне — Daemon._close_tab.
# Явный запрос агента закрыть вкладку (close_tab, Page.close, Browser.close) на Chrome владельца проходит то же правило:
# чужую вкладку закрыть нельзя. BU_GUARD_CLOSE=1 включает это и на другом Chrome (тесты).
CLOSE_REFUSED = ("закрывать можно только вкладки, открытые через демон (свои вкладки агента); чужую вкладку владельца "
                 "не закрываем (06.12: таймаут скрина закрыл его web.telegram.org). Уйди с неё: switch_tab на свою "
                 "вкладку или finish_task().")
PROFILES = [
    Path.home() / "Library/Application Support/Google/Chrome",
    Path.home() / "Library/Application Support/Microsoft Edge",
    Path.home() / "Library/Application Support/Microsoft Edge Beta",
    Path.home() / "Library/Application Support/Microsoft Edge Dev",
    Path.home() / "Library/Application Support/Microsoft Edge Canary",
    Path.home() / ".config/google-chrome",
    Path.home() / ".config/chromium",
    Path.home() / ".config/chromium-browser",
    Path.home() / ".config/microsoft-edge",
    Path.home() / ".config/microsoft-edge-beta",
    Path.home() / ".config/microsoft-edge-dev",
    Path.home() / "AppData/Local/Google/Chrome/User Data",
    Path.home() / "AppData/Local/Chromium/User Data",
    Path.home() / "AppData/Local/Microsoft/Edge/User Data",
    Path.home() / "AppData/Local/Microsoft/Edge Beta/User Data",
    Path.home() / "AppData/Local/Microsoft/Edge Dev/User Data",
    Path.home() / "AppData/Local/Microsoft/Edge SxS/User Data",
]
INTERNAL = ("chrome://", "chrome-untrusted://", "devtools://", "chrome-extension://", "about:")
BU_API = "https://api.browser-use.com/api/v3"
REMOTE_ID = os.environ.get("BU_BROWSER_ID")
API_KEY = os.environ.get("BROWSER_USE_API_KEY")

# Любой Browser/Page.setDownloadBehavior (даже behavior=default) навсегда, до перезапуска Chrome,
# подменяет менеджер загрузок профиля на DevToolsDownloadManagerDelegate. Тот не переопределяет
# OpenDownload/ShowDownloadInShell — «Открыть» и «Показать в папке» в Chrome молча перестают работать
# (content/browser/devtools/protocol/devtools_download_manager_delegate.h; проверено 02.10.2026).
# На личном Chrome владельца (локальный профиль, BU_NAME=default) вызов запрещён.
DL_METHODS = ("Browser.setDownloadBehavior", "Page.setDownloadBehavior")
OWNER_CHROME = (NAME == "default" and not os.environ.get("BU_CDP_WS") and not REMOTE_ID) \
    or os.environ.get("BU_OWNER_LIKE") == "1"   # проверка поведения Chrome владельца на своём профиле (tests/allow_once_e2e.sh)
GUARD_CLOSE = OWNER_CHROME or os.environ.get("BU_GUARD_CLOSE") == "1"
DL_BLOCKED = ("setDownloadBehavior запрещён на Chrome владельца: ломает «Открыть»/«Показать в папке» до перезапуска Chrome. "
              "Качай helpers.fetch_file(url) или download(trigger) — они берут байты через fetch страницы.")

# Менеджер паролей Chrome закрыт для скриптов (ночной аудит безопасности 05.11.2026). Через CDP скрипт мог открыть
# chrome://password-manager и вызвать chrome.passwordsPrivate.requestPlaintextPassword — это все сохранённые
# пароли открытым текстом. API есть и на chrome://settings (проверено 05.11), поэтому отказ трёх видов:
#   1) адрес менеджера паролей (chrome://…passw…) или строка passwordsPrivate в любых параметрах любого вызова;
#   2) attach к вкладке, которая уже на менеджере паролей; любой вызов в сессии такой вкладки
#      (адрес chrome://-вкладок перечитывается на каждом вызове — внутренняя навигация тоже ловится);
#   3) выполнение кода (Runtime/Debugger/…) во вкладке chrome://settings*, кроме PW_SETTINGS_OK.
# Target.sendMessageToTarget и Target.exposeDevToolsProtocol обходят сессии — запрещены целиком.
# Секреты для автоматики — файлы ~/.config/local-secrets/*.env (600).
PW_PARAM_RE = re.compile(r"chrome:/*[^\s\"']*passw|passwordsprivate", re.I)
PW_PAGE_RE = re.compile(r"^chrome://(password-manager|settings/passwords)", re.I)
PW_CODE_METHODS = ("Runtime.evaluate", "Runtime.callFunctionOn", "Runtime.compileScript", "Runtime.runScript",
                   "Runtime.addBinding", "Debugger.", "Page.addScriptToEvaluateOnNewDocument", "Page.createIsolatedWorld",
                   "DOM.", "DOMDebugger.", "Input.", "Overlay.")
PW_SETTINGS_OK = {"chrome.send('resetAutoOpenFileTypes')"}   # interaction-skills/downloads.md
PW_RAW_METHODS = ("Target.sendMessageToTarget", "Target.exposeDevToolsProtocol")
PW_BLOCKED = ("менеджер паролей Chrome закрыт для скриптов (аудит 05.11.2026): chrome://password-manager, "
              "chrome://settings/passwords, passwordsPrivate и выполнение кода на chrome://settings запрещены. "
              "Пароль для автоматики — отдельный файл ~/.config/local-secrets/<имя>.env с правами 600.")


def log(msg):
    open(LOG, "a").write(f"{msg}\n")


def get_ws_url():
    if url := os.environ.get("BU_CDP_WS"):
        return url
    for base in PROFILES:
        try:
            port, path = (base / "DevToolsActivePort").read_text().strip().split("\n", 1)
        except (FileNotFoundError, NotADirectoryError):
            continue
        deadline = time.time() + 30
        while True:
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.settimeout(1)
            try:
                probe.connect(("127.0.0.1", int(port.strip())))
                break
            except OSError:
                if time.time() >= deadline:
                    raise RuntimeError(
                        f"Chrome's remote-debugging page is open, but DevTools is not live yet on 127.0.0.1:{port.strip()} — if Chrome opened a profile picker, choose your normal profile first, then tick the checkbox and click Allow if shown"
                    )
                time.sleep(1)
            finally:
                probe.close()
        return f"ws://127.0.0.1:{port.strip()}{path.strip()}"
    raise RuntimeError(f"DevToolsActivePort not found in {[str(p) for p in PROFILES]} — enable chrome://inspect/#remote-debugging, or set BU_CDP_WS for a remote browser")


def stop_remote():
    if not REMOTE_ID or not API_KEY: return
    try:
        req = urllib.request.Request(
            f"{BU_API}/browsers/{REMOTE_ID}",
            data=json.dumps({"action": "stop"}).encode(),
            method="PATCH",
            headers={"X-Browser-Use-API-Key": API_KEY, "Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=15).read()
        log(f"stopped remote browser {REMOTE_ID}")
    except Exception as e:
        log(f"stop_remote failed ({REMOTE_ID}): {e}")


def is_real_page(t):
    return t["type"] == "page" and not t.get("url", "").startswith(INTERNAL)


def _owner_dead(owner):
    """owner = "pid:starttime" (helpers._owner). Процесса нет или pid занят другим (другое время старта) — True."""
    if not owner: return False
    try:
        pid, start = owner.split(":", 1)
        st = Path(f"/proc/{int(pid)}/stat").read_text()
        return st.rsplit(")", 1)[1].split()[19] != start
    except FileNotFoundError:
        return True
    except Exception:
        return False


class Daemon:
    def __init__(self):
        self.cdp = None
        self.session = None
        self.agents = {}  # agent -> {"sid", "tid", "own", "last"}
        self.events = deque(maxlen=BUF)
        self.dialog = None
        self.stop = None  # asyncio.Event, set inside start()
        self.sess = {}    # sessionId -> [targetId, url] — для запрета менеджера паролей
        self.touch = {}   # targetId -> время последнего обращения агента к вкладке (ADS_IDLE)
        self.created = {} # targetId -> agent ("-" без агента): вкладки, созданные через демон (ADS_IDLE)
        self.owner = {}   # agent или targetId (вкладка крона без агента) -> "pid:starttime" процесса-хозяина

    async def attach_first_page(self):
        """Attach to a real page (or any page). Sets self.session. Returns attached target or None."""
        targets = (await self.cdp.send_raw("Target.getTargets"))["targetInfos"]
        pages = [t for t in targets if is_real_page(t)]
        if not pages:
            # Пустая вкладка уже есть — берём её: новая about:blank на каждый старт демона копилась
            # (Chrome робота :9241, 17.10.2026: 25 пустых вкладок за двое суток).
            pages = [t for t in targets if t["type"] == "page" and t.get("url") == "about:blank"][:1]
        if not pages:
            # No real pages — create one instead of attaching to omnibox popup
            tid = (await self.cdp.send_raw("Target.createTarget", {"url": "about:blank"}))["targetId"]
            self.created[tid] = "-"
            log(f"no real pages found, created about:blank ({tid})")
            pages = [{"targetId": tid, "url": "about:blank", "type": "page"}]
        self.session = (await self.cdp.send_raw(
            "Target.attachToTarget", {"targetId": pages[0]["targetId"], "flatten": True}
        ))["sessionId"]
        log(f"attached {pages[0]['targetId']} ({pages[0].get('url','')[:80]}) session={self.session}")
        for d in ("Page", "DOM", "Runtime", "Network"):
            try:
                await asyncio.wait_for(
                    self.cdp.send_raw(f"{d}.enable", session_id=self.session),
                    timeout=5
                )
            except Exception as e:
                log(f"enable {d}: {e}")
        return pages[0]

    async def start(self):
        self.stop = asyncio.Event()
        url = get_ws_url()
        self.ws_url = url
        log(f"connecting to {url}")
        self.cdp = CDPClient(url)
        # Одно «Разрешить» владельца = соединение навсегда (08.10.2026).
        # 1) Клиентский keepalive выключен: websockets по умолчанию рвёт WS, если Chrome не ответил на пинг
        #    за 20 с (долгий скриншот, подвисшая вкладка), а каждое новое подключение снова зовёт окно Allow.
        #    Сокет локальный: настоящий обрыв (Chrome закрыт) всё равно виден сразу.
        # 2) Рукопожатие с Chrome владельца ждёт клика до BU_ALLOW_WAIT с (6 ч), а не 10 с: окно висит одно,
        #    admin.ensure_daemon пока не плодит новых демонов (смотрит pid-файл).
        import functools, cdp_use.client as _cc
        _orig_connect = getattr(_cc.websockets, "_bh_orig_connect", _cc.websockets.connect)
        _cc.websockets._bh_orig_connect = _orig_connect
        _cc.websockets.connect = functools.partial(
            _orig_connect, ping_interval=None,
            **({"open_timeout": float(os.environ.get("BU_ALLOW_WAIT", "21600"))} if OWNER_CHROME else {}))
        nag = None
        if OWNER_CHROME:
            # 30.11: окно «Разрешить» умершего демона остаётся в Chrome навсегда (73 сироты за 27–29.11).
            # Под замком уборщика: надгробия этого Chrome → сначала убрать очередь; не вышло — не подключаться.
            # Потом запись ожидания (pid + адрес): умрём до ответа — finally в __main__ снимет своё окно.
            why = await asyncio.to_thread(_allow_before_connect, url)
            if why:
                raise RuntimeError(f"orphan-allow: {why}")
            log("waiting for owner to click «Разрешить» in Chrome (if the prompt is shown)")
            # 3) Рукопожатие висит дольше 6 с → окно «Разрешить» ждёт владельца: кнопка ему в Telegram
            #    (chrome-allow notify, сам не чаще раза в 10 мин; нажатие жмёт окно через бот ОСМОЗГ).
            async def _nag():
                await asyncio.sleep(6)
                first = True
                while True:
                    log("handshake still pending -> chrome-allow notify")
                    if first:
                        # 29.11: одна запись в инциденты на ночь (штамп в admin.note_allow_pending), а не от каждого таймера.
                        first = False
                        try:
                            from admin import note_allow_pending
                            await asyncio.to_thread(note_allow_pending, NAME, os.getpid())
                        except Exception as e:
                            log(f"note_allow_pending: {e}")
                    try:
                        await asyncio.create_subprocess_exec(
                            os.environ.get("BU_CHROME_ALLOW") or os.path.expanduser("~/.local/bin/chrome-allow"), "notify",
                            env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")},
                            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    except Exception as e:
                        log(f"chrome-allow notify: {e}")
                    await asyncio.sleep(600)
            nag = asyncio.create_task(_nag())
        try:
            await self.cdp.start()
        except Exception as e:
            raise RuntimeError(f"CDP WS handshake failed: {e} -- click Allow in Chrome if prompted, then retry")
        finally:
            if nag:
                nag.cancel()
        if OWNER_CHROME:
            import allow_sweep
            allow_sweep.clear_wait(NAME, os.getpid())   # рукопожатие прошло — нашего окна в очереди нет
            log("handshake done, allow-wait record cleared")
        await self.attach_first_page()
        await self.tab_guard()
        # Chrome перезапустили / WS оборвался → демон выходит, следующий вызов ensure_daemon поднимет
        # свежий на актуальный адрес. Иначе демон живёт с мёртвым соединением и каждый вызов
        # получает «no close frame received or sent» (lisw-robot, 15–17.10.2026: Chrome :9241
        # перезапущен 15.10 18:51, демон с 14.10 отвечал этим двое суток).
        async def _watch_ws(task):
            try: await task
            except BaseException: pass
            log("CDP connection closed -> daemon exits")
            self.stop.set()
        self._ws_watch = asyncio.create_task(_watch_ws(self.cdp._message_handler_task))
        orig = self.cdp._event_registry.handle_event
        mark_js = "if(!document.title.startsWith('\U0001F7E2'))document.title='\U0001F7E2 '+document.title"
        async def tap(method, params, session_id=None):
            self.events.append({"method": method, "params": params, "session_id": session_id})
            if method == "Target.attachedToTarget":
                ti = params.get("targetInfo") or {}
                self.sess[params.get("sessionId")] = [ti.get("targetId"), ti.get("url", "")]
            elif method == "Target.detachedFromTarget":
                self.sess.pop(params.get("sessionId"), None)
            if method in ("Target.detachedFromTarget", "Target.targetDestroyed", "Target.targetCrashed"):
                # Вкладку агента закрыли (владелец или сам агент через Target.closeTarget): забыть её,
                # следующий вызов агента получит свежую. Иначе «No target with given id found» навсегда.
                gone_t, gone_s = params.get("targetId"), params.get("sessionId")
                if method == "Target.detachedFromTarget" and gone_s in getattr(self, "_probe_sids", ()):
                    self._probe_sids.discard(gone_s); gone_t = gone_s = None   # проверка видимости (_visible), вкладка жива
                if method == "Target.targetDestroyed" and gone_t:
                    self.touch.pop(gone_t, None); self.created.pop(gone_t, None)
                for ag, a in list(self.agents.items()):
                    if (gone_t and gone_t in (a.get("tid"), a.get("own"))) or (gone_s and gone_s == a.get("sid")):
                        self.agents.pop(ag, None); log(f"agent {ag[:12]}: tab gone ({method}), forgotten")
            if method == "Page.javascriptDialogOpening":
                self.dialog = params
            elif method == "Page.javascriptDialogClosed":
                self.dialog = None
            elif method in ("Page.loadEventFired", "Page.domContentEventFired"):
                try: await asyncio.wait_for(self.cdp.send_raw("Runtime.evaluate", {"expression": mark_js}, session_id=self.session), timeout=2)
                except Exception: pass
            return await orig(method, params, session_id)
        self.cdp._event_registry.handle_event = tap

    async def tab_guard(self):
        """Страниц больше TAB_LIMIT → закрыть пустые about:blank без подключённого клиента.
        attached=false = вкладку держал умерший демон (systemd убил его вместе с oneshot-юнитом),
        живые вкладки агентов и сессия этого демона подключены и не трогаются. Последнюю
        страницу не закрываем никогда: без окон Chrome выходит."""
        if OWNER_CHROME or TAB_LIMIT <= 0: return 0
        try:
            targets = (await asyncio.wait_for(self.cdp.send_raw("Target.getTargets"), timeout=10))["targetInfos"]
        except Exception as e:
            log(f"tab_guard: {e}"); return 0
        pages = [t for t in targets if t["type"] == "page"]
        if len(pages) <= TAB_LIMIT: return 0
        mine = {a.get(k) for a in self.agents.values() for k in ("tid", "own")}
        idle = [t for t in pages if t.get("url") in ("about:blank", "") and not t.get("attached")
                and t["targetId"] not in mine]
        idle = idle[:max(0, len(pages) - 1)]
        closed = 0
        for t in idle:
            closed += await self._close_tab(t["targetId"], "tab_guard", orphan_blank=True)
        log(f"tab_guard: {len(pages)} pages > {TAB_LIMIT}, closed {closed} orphan about:blank")
        return closed

    async def close_agent_tabs(self):
        """Выход демона (SIGTERM от systemd, shutdown): закрыть свои вкладки агентов. Иначе их id
        умирают вместе с демоном, новый демон заводит новую вкладку, а старая висит до перезапуска
        Chrome (linkedin-services-watch каждые 20 мин → ~72 пустые вкладки в сутки)."""
        for agent, a in list(self.agents.items()):
            await self._release_agent(a, f"agent {agent[:12]}: daemon exit")
        self.agents.clear()

    async def _target_info(self, tid):
        try:
            r = await asyncio.wait_for(self.cdp.send_raw("Target.getTargetInfo", {"targetId": tid}), timeout=5)
            return r.get("targetInfo") or {}
        except Exception:
            return {}

    async def _is_created(self, tid):
        """Вкладку создал этот демон: она в self.created, либо это всплывающее окно, открытое из такой вкладки
        (window.open / target=_blank в своей вкладке агента) — тогда она тоже записывается в self.created."""
        if not tid: return False
        if tid in self.created: return True
        opener = (await self._target_info(tid)).get("openerId")
        if opener and opener in self.created:
            self.created[tid] = self.created[opener]
            return True
        return False

    async def _close_tab(self, tid, why, sid=None, orphan_blank=False):
        """Единственное место, где демон закрывает вкладку (см. CLOSE_REFUSED). Своя (self.created) — закрыть.
        Чужая — не закрывать: отцепить свою сессию sid (если дана) и забыть. orphan_blank — страж вкладок на
        Chrome робота/Тани: пустая about:blank без подключённых клиентов (сирота умершего демона) закрывается,
        хотя её создал другой демон; на Chrome владельца исключения нет. Возвращает 1, если вкладка закрыта."""
        if not tid: return 0
        if not await self._is_created(tid):
            ok = False
            if orphan_blank and not GUARD_CLOSE:
                info = await self._target_info(tid)
                ok = bool(info) and info.get("url", "") in ("about:blank", "") and not info.get("attached")
            if not ok:
                if sid:
                    try: await asyncio.wait_for(self.cdp.send_raw("Target.detachFromTarget", {"sessionId": sid}), timeout=5)
                    except Exception as e: log(f"{why}: detach {sid}: {e}")
                    self.sess.pop(sid, None)
                self.touch.pop(tid, None)
                log(f"{why}: tab {tid} not created by this daemon -> {'detached, ' if sid else ''}left open")
                return 0
        try:
            await asyncio.wait_for(self.cdp.send_raw("Target.closeTarget", {"targetId": tid}), timeout=5)
        except Exception as e:
            log(f"{why}: close {tid}: {e}"); return 0
        self.created.pop(tid, None); self.touch.pop(tid, None)
        log(f"{why}: tab {tid} closed")
        return 1

    async def _release_agent(self, a, why):
        """Агент уходит (простой, выход демона, зависшая вкладка): своя вкладка закрывается, если это не передача
        владельцу («👉», сайт с его входом); вкладка, на которую агент переключился (switch_tab), — по тому же
        правилу _close_tab: своя закрывается, чужая только отцепляется."""
        cur, own = a.get("tid"), a.get("own")
        for t in dict.fromkeys(x for x in (cur, own) if x):
            if await self._is_created(t) and await self._is_handoff(t):
                log(f"{why}: handoff/owner-site tab {t} kept for owner"); continue
            await self._close_tab(t, why, sid=a.get("sid") if t == cur else None)

    async def _target_url(self, tid):
        try:
            r = await asyncio.wait_for(self.cdp.send_raw("Target.getTargetInfo", {"targetId": tid}), timeout=5)
            return (r.get("targetInfo") or {}).get("url", "")
        except Exception:
            return ""

    async def _pw_guard(self, method, params, sid):
        """Причина отказа (строка) или None. См. PW_BLOCKED."""
        if method in PW_RAW_METHODS:
            return "raw"
        try: blob = json.dumps(params, ensure_ascii=False)
        except Exception: blob = str(params)
        if PW_PARAM_RE.search(blob):
            return "param"
        if method == "Target.attachToTarget" and PW_PAGE_RE.search(await self._target_url(params.get("targetId"))):
            return "attach"
        if method.startswith(("Target.", "Browser.")) or not sid:
            return None
        s = self.sess.get(sid)
        if not s or not s[0]:
            return None
        # Адрес перечитывается перед каждым выполнением кода и на любой chrome://-вкладке: вкладка могла
        # уйти на chrome:// через history.back()/внутреннюю навигацию, кэш об этом не знает.
        if method.startswith(PW_CODE_METHODS) or s[1].startswith("chrome") or not s[1]:
            s[1] = await self._target_url(s[0]) or s[1]
        if PW_PAGE_RE.search(s[1]):
            return "page"
        if s[1].lower().startswith("chrome://settings") and method.startswith(PW_CODE_METHODS) \
                and (params.get("expression") or "").strip() not in PW_SETTINGS_OK:
            return "settings-code"
        return None

    async def _enable(self, sid):
        for d in ("Page", "DOM", "Runtime", "Network"):
            try: await asyncio.wait_for(self.cdp.send_raw(f"{d}.enable", session_id=sid), timeout=5)
            except Exception as e: log(f"enable {d}: {e}")

    async def _agent_tab(self, agent):
        """Своя вкладка агента: создаётся при первом обращении, дальше переиспользуется."""
        a = self.agents.get(agent)
        if a: return a
        await self.tab_guard()
        params = {"url": "about:blank", "background": True}
        if AGENT_WINDOW: params["newWindow"] = True
        tid = (await asyncio.wait_for(self.cdp.send_raw("Target.createTarget", params), timeout=20))["targetId"]
        sid = (await asyncio.wait_for(self.cdp.send_raw("Target.attachToTarget", {"targetId": tid, "flatten": True}), timeout=20))["sessionId"]
        await self._enable(sid)
        a = self.agents[agent] = {"sid": sid, "tid": tid, "own": tid, "last": time.time()}
        self.created[tid] = agent; self.touch[tid] = time.time()
        log(f"agent {agent[:12]}: own tab {tid} window={AGENT_WINDOW}")
        return a

    async def _is_handoff(self, tid):
        """Вкладка-передача владельцу («👉 …» в заголовке): агент заполнил форму и ждёт его капчу/клик.
        Её не закрываем ни по простою, ни при выходе демона — только забываем (09.11, grants-push-1109:
        вкладки eGain/Meridian/Akamai пропадали через 30 мин, владелец находил пустоту)."""
        try:
            r = await asyncio.wait_for(self.cdp.send_raw("Target.getTargetInfo", {"targetId": tid}), timeout=5)
            info = r.get("targetInfo") or {}
            if HANDOFF(info.get("title")):
                return True
            # 02.12: владелец вошёл в RBC во вкладке агента (фоновая вкладка в его окне), агент ушёл —
            # демон закрыл её по простою вместе с кабинетом банка. Вкладку на сайте с личным входом
            # владельца (sitegate.OWNER_LOGIN_SITES) считаем его: не закрываем, только забываем.
            return _owner_site(info.get("url", ""))
        except Exception:
            return False

    async def _gc_agents(self):
        now = time.time()
        for agent, a in list(self.agents.items()):
            if now - a["last"] < AGENT_IDLE: continue
            del self.agents[agent]
            await self._release_agent(a, f"agent {agent[:12]}: idle")

    async def _ads_sweep(self):
        """Закрыть вкладки агентов, простоявшие на Ads Manager дольше ADS_IDLE. См. ADS_IDLE."""
        if ADS_IDLE <= 0 or not self.cdp: return 0
        cand = {a["own"]: ag for ag, a in self.agents.items() if a.get("own")}
        for t, ag in self.created.items(): cand.setdefault(t, ag)
        if not cand: return 0
        try:
            targets = (await asyncio.wait_for(self.cdp.send_raw("Target.getTargets"), timeout=10))["targetInfos"]
        except Exception as e:
            log(f"ads_sweep: {e}"); return 0
        now, closed = time.time(), 0
        for t in targets:
            tid = t.get("targetId")
            if tid not in cand or t.get("type") != "page" or not ADS_RX.match(t.get("url", "")): continue
            idle = now - self.touch.get(tid, 0)
            if idle < ADS_IDLE: continue
            if t.get("title", "").lstrip().startswith("\U0001F449"): continue  # передача владельцу
            u = urllib.parse.urlsplit(t["url"])
            closed += await self._close_tab(tid, f"ads_sweep: agent {str(cand[tid])[:12]}: {u.netloc}{u.path} idle {idle:.0f}s > {ADS_IDLE}s")
            self.touch.pop(tid, None); self.created.pop(tid, None)
        return closed

    def _created_file(self):
        return STATE / f"created-{NAME}.json"

    def _load_created(self):
        """Свои вкладки прошлого демона этого Chrome (тот же адрес браузера) — в self.created, простой с момента загрузки."""
        try:
            d = json.loads(self._created_file().read_text())
            if d.get("browser") != self._browser_id(): return
            now = time.time()
            for tid, ag in (d.get("tabs") or {}).items():
                if tid not in self.created:
                    self.created[tid] = ag; self.touch.setdefault(tid, now)
            if d.get("tabs"): log(f"{time.strftime('%F %T')} idle_sweep: {len(d['tabs'])} tabs of previous daemon remembered")
        except FileNotFoundError: pass
        except Exception as e: log(f"idle_sweep: load created: {e}")

    def _save_created(self):
        snap = dict(self.created)
        if snap == getattr(self, "_saved", None): return
        try:
            STATE.mkdir(parents=True, exist_ok=True)
            tmp = self._created_file().with_suffix(".tmp")
            tmp.write_text(json.dumps({"browser": self._browser_id(), "tabs": snap}))
            tmp.replace(self._created_file()); self._saved = snap
        except Exception as e: log(f"idle_sweep: save created: {e}")

    def _browser_id(self):
        """Адрес браузера без хоста: у каждого запуска Chrome свой /devtools/browser/<uuid>."""
        return (getattr(self, "ws_url", "") or "").rsplit("/", 1)[-1]

    async def _visible(self, tid):
        """Владелец смотрит на вкладку прямо сейчас (активная вкладка его окна). Проверить не вышло — считаем «да»."""
        try:
            sid = (await asyncio.wait_for(self.cdp.send_raw("Target.attachToTarget", {"targetId": tid, "flatten": True}), timeout=5))["sessionId"]
            self.__dict__.setdefault("_probe_sids", set()).add(sid)   # её отключение — не «вкладку закрыли» (tap)
        except Exception:
            return True
        try:
            r = await asyncio.wait_for(self.cdp.send_raw("Runtime.evaluate", {"expression": "document.visibilityState", "returnByValue": True}, session_id=sid), timeout=5)
            return ((r or {}).get("result") or {}).get("value") != "hidden"
        except Exception:
            return True
        finally:
            try: await asyncio.wait_for(self.cdp.send_raw("Target.detachFromTarget", {"sessionId": sid}), timeout=5)
            except Exception: pass
            self.sess.pop(sid, None)

    def _forget_tab(self, tid):
        """Вкладку закрыли — агенты, стоявшие на ней, забываются (следующий вызов получит свою новую)."""
        for ag, a in list(self.agents.items()):
            if tid == a.get("tid"):
                self.agents.pop(ag, None)
            elif tid == a.get("own"):
                a["own"] = None   # агент работает в другой вкладке (switch_tab), закрыта его пустая своя

    async def _idle_sweep(self):
        """Закрыть свои вкладки (self.created), к которым не обращались дольше TAB_IDLE. См. TAB_IDLE."""
        if TAB_IDLE <= 0 or not self.cdp: return 0
        if not getattr(self, "_created_loaded", False):
            self._created_loaded = True; self._load_created()
        if not self.created: self._save_created(); return 0
        try:
            targets = (await asyncio.wait_for(self.cdp.send_raw("Target.getTargets"), timeout=10))["targetInfos"]
        except Exception as e:
            log(f"idle_sweep: {e}"); return 0
        live = {t.get("targetId"): t for t in targets}
        for tid in [t for t in self.created if t not in live]:
            self.created.pop(tid, None); self.touch.pop(tid, None)
        now, closed = time.time(), 0
        for tid, ag in list(self.created.items()):
            t = live.get(tid) or {}
            if t.get("type") != "page": continue
            idle = now - self.touch.setdefault(tid, now)
            url, title = t.get("url", ""), t.get("title", "")
            dead = _owner_dead(self.owner.get(ag) if ag != "-" else self.owner.get(tid))
            blank = url in ("about:blank", "") and idle >= BLANK_IDLE
            if not dead and not blank and idle < TAB_IDLE: continue
            u = urllib.parse.urlsplit(url)
            where = f"{u.netloc}{u.path}"[:120] or url[:40]
            if HANDOFF(title): continue                    # передача владельцу
            if MONEY_RX.search(u.hostname or ""):
                if tid not in getattr(self, "_kept_logged", set()):
                    self.__dict__.setdefault("_kept_logged", set()).add(tid)
                    log(f"{time.strftime('%F %T')} idle_sweep: agent {str(ag)[:12]}: {where} — банк/деньги, оставлена владельцу")
                continue
            if _owner_site(url) and not blank and await self._visible(tid):
                self.touch[tid] = now   # владелец смотрит на неё сейчас — следующая проверка через TAB_IDLE
                log(f"{time.strftime('%F %T')} idle_sweep: agent {str(ag)[:12]}: {where} — владелец на ней, не трогаю")
                continue
            self._forget_tab(tid)
            why = "owner process gone" if dead else (f"blank idle {idle:.0f}s > {BLANK_IDLE}s" if blank else f"idle {idle:.0f}s > {TAB_IDLE}s")
            closed += await self._close_tab(tid, f"{time.strftime('%F %T')} idle_sweep: agent {str(ag)[:12]}: {where} {why}")
        used = set(self.agents) | set(self.created) | set(self.created.values())
        for k in [k for k, v in self.owner.items() if k not in used and _owner_dead(v)]:
            self.owner.pop(k, None)
        self._save_created()
        return closed

    async def _release(self, agent):
        """finish_task() агента: закрыть его вкладки — свою и все, что он создал через демон (new_tab, всплывашки).
        Оставляются «👉» и банк/деньги (MONEY_RX); чужие (владельца) только отцепляются."""
        a = self.agents.pop(agent, None) or {}
        tids = [x for x in (a.get("tid"), a.get("own")) if x] + [t for t, ag in self.created.items() if ag == agent]
        closed = 0
        for tid in dict.fromkeys(tids):
            if await self._is_created(tid):
                info = await self._target_info(tid)
                if HANDOFF(info.get("title")) or MONEY_RX.search(urllib.parse.urlsplit(info.get("url", "")).hostname or ""):
                    log(f"agent {agent[:12]}: finish_task: handoff/money tab {tid} kept for owner"); continue
            closed += await self._close_tab(tid, f"{time.strftime('%F %T')} agent {agent[:12]}: finish_task",
                                            sid=a.get("sid") if tid == a.get("tid") else None)
        return closed

    async def sweeper(self):
        """Раз в SWEEP_EVERY с: простой агентов (AGENT_IDLE), вкладки Ads Manager (ADS_IDLE) и свои вкладки без
        обращений (TAB_IDLE) — даже когда запросов нет (раньше уборка шла только на входящем вызове)."""
        while True:
            await asyncio.sleep(SWEEP_EVERY)
            try:
                await self._gc_agents()
                await self._ads_sweep()
                await self._idle_sweep()
            except Exception as e:
                log(f"sweeper: {e}")

    def _touch(self, agent, a, method, params, sid):
        """Отметить, к какой вкладке агент обратился (ADS_IDLE считает простой от последнего обращения)."""
        now = time.time()
        tid = (params or {}).get("targetId") if method.startswith("Target.") else None
        if not tid and sid:
            tid = (self.sess.get(sid) or [None])[0] or (a.get("tid") if a and sid == a.get("sid") else None)
        if tid: self.touch[tid] = now

    async def handle(self, req):
        meta = req.get("meta")
        agent = req.get("agent")
        if meta == "drain_events":
            out = list(self.events); self.events.clear()
            return {"events": out}
        if meta == "pending_dialog": return {"dialog": self.dialog}
        if meta == "shutdown":    self.stop.set(); return {"ok": True}
        if meta == "release":
            n = await self._release(agent) if agent else 0
            return {"ok": True, "closed": n}
        await self._gc_agents()
        if agent and req.get("owner"): self.owner[agent] = req["owner"]
        a = self.agents.get(agent) if agent else None
        if a: a["last"] = time.time()
        if meta in ("session", "target") and agent and not a: a = await self._agent_tab(agent)
        if meta == "session":     return {"session_id": a["sid"] if a else self.session}
        if meta == "target":      return {"target_id": a["tid"] if a else None}
        if meta == "set_session":
            sid = req.get("session_id")
            if agent:
                a = self.agents.setdefault(agent, {"own": None})
                a.update(sid=sid, tid=req.get("target_id"), last=time.time())
            else:
                self.session = sid
            try:
                await asyncio.wait_for(self.cdp.send_raw("Page.enable", session_id=sid), timeout=3)
                await asyncio.wait_for(self.cdp.send_raw("Runtime.evaluate", {"expression": "if(!document.title.startsWith('\U0001F7E2'))document.title='\U0001F7E2 '+document.title"}, session_id=sid), timeout=2)
            except Exception: pass
            return {"session_id": sid}

        method = req["method"]
        params = req.get("params") or {}
        if OWNER_CHROME and method in DL_METHODS:
            log(f"blocked {method} from agent {str(agent)[:12]}")
            return {"error": DL_BLOCKED}
        pw = await self._pw_guard(method, params, req.get("session_id") or (a["sid"] if a else self.session))
        if pw:
            log(f"blocked password-manager ({pw}) {method} from agent {str(agent)[:12]}")
            return {"error": PW_BLOCKED}
        if GUARD_CLOSE and method in ("Target.closeTarget", "Page.close", "Browser.close"):
            sid0 = req.get("session_id") or (a["sid"] if a else self.session)
            tid0 = params.get("targetId") if method == "Target.closeTarget" else (self.sess.get(sid0) or [None])[0] \
                or (a.get("tid") if a and sid0 == a.get("sid") else None)
            if method == "Browser.close" or not await self._is_created(tid0):
                log(f"refused {method} {tid0} from agent {str(agent)[:12]}: not created by this daemon")
                return {"error": CLOSE_REFUSED}
        # Browser-level Target.* calls must not use a session (stale or otherwise).
        # For everything else, explicit session in req wins; else default.
        browser_level = method.startswith(("Target.", "Browser."))
        if agent and not a and not browser_level and not req.get("session_id"):
            a = await self._agent_tab(agent)
        default = a["sid"] if a else self.session
        sid = None if browser_level else (req.get("session_id") or default)
        self._touch(agent, a, method, params, sid)
        try:
            res = await asyncio.wait_for(self.cdp.send_raw(method, params, session_id=sid), timeout=CALL_TIMEOUT)
            if method == "Target.attachToTarget" and isinstance(res, dict) and res.get("sessionId"):
                self.sess.setdefault(res["sessionId"], [params.get("targetId"), ""])
            if method == "Target.createTarget" and isinstance(res, dict) and res.get("targetId"):
                self.created[res["targetId"]] = agent or "-"; self.touch[res["targetId"]] = time.time()
                if not agent and req.get("owner"): self.owner[res["targetId"]] = req["owner"]
            return {"result": res}
        except asyncio.TimeoutError:
            log(f"timeout {CALL_TIMEOUT:.0f}s: {method} session={sid}")
            if a and sid == a.get("sid"):
                # Вкладка не отвечает: агент забывается, следующий вызов получит свежую свою вкладку. Свою зависшую
                # закрываем; чужую (switch_tab на вкладку владельца) только отцепляем — см. CLOSE_REFUSED.
                self.agents.pop(agent, None)
                await self._release_agent(a, f"agent {str(agent)[:12]}: timeout {method}")
            return {"error": f"CDP {method} timed out after {CALL_TIMEOUT:.0f}s (tab hung?)"}
        except Exception as e:
            msg = str(e)
            if "Session with given id not found" in msg and a and sid == a["sid"]:
                # Закрыл вспомогательную вкладку → назад в свою основную; её тоже нет → новая.
                own = a.get("own")
                try:
                    if not own or own == a.get("tid"): raise RuntimeError("no own tab")
                    a["sid"] = (await self.cdp.send_raw("Target.attachToTarget", {"targetId": own, "flatten": True}))["sessionId"]
                    a["tid"] = own
                    await self._enable(a["sid"])
                    log(f"agent {agent[:12]}: stale session {sid}, back to own tab {own}")
                except Exception:
                    log(f"agent {agent[:12]}: stale session {sid}, new own tab")
                    self.agents.pop(agent, None)
                    a = await self._agent_tab(agent)
                return {"result": await self.cdp.send_raw(method, params, session_id=a["sid"])}
            if "Session with given id not found" in msg and sid == self.session and sid:
                log(f"stale session {sid}, re-attaching")
                if await self.attach_first_page():
                    return {"result": await self.cdp.send_raw(method, params, session_id=self.session)}
            return {"error": msg}


async def serve(d):
    if os.path.exists(SOCK):
        os.unlink(SOCK)

    async def handler(reader, writer):
        try:
            line = await reader.readline()
            if not line: return
            resp = await d.handle(json.loads(line))
            writer.write((json.dumps(resp, default=str) + "\n").encode())
            await writer.drain()
        except Exception as e:
            log(f"conn: {e}")
            try:
                writer.write((json.dumps({"error": str(e)}) + "\n").encode())
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()

    server = await asyncio.start_unix_server(handler, path=SOCK)
    os.chmod(SOCK, 0o600)
    log(f"listening on {SOCK} (name={NAME}, remote={REMOTE_ID or 'local'})")
    async with server:
        await d.stop.wait()


async def main():
    d = Daemon()
    await d.start()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, d.stop.set)
    sweep = asyncio.create_task(d.sweeper())
    try:
        await serve(d)
    finally:
        sweep.cancel()
        await d.close_agent_tabs()


def already_running():
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(1)
        s.connect(SOCK); s.close(); return True
    except (FileNotFoundError, ConnectionRefusedError, socket.timeout):
        pass
    # 29.11: другой демон этого профиля жив и ждёт рукопожатия (сокета ещё нет) — второе подключение
    # к Chrome владельца открыло бы второе окно «Разрешить». Выходим, первый остаётся ждать.
    try:
        from admin import _pending_pid
        pid = _pending_pid(NAME)
        return bool(pid) and pid != os.getpid()
    except Exception:
        return False


SWEEP_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "allow_sweep.py")


def _allow_before_connect(url):
    """Перед рукопожатием с Chrome владельца (в потоке): None — подключаемся, строка — причина отказа."""
    import subprocess, allow_sweep
    with allow_sweep.locked(wait=120):
        r = subprocess.run(["/usr/bin/python3", "-I", SWEEP_PY, "before-connect", "--nolock",
                            "--name", NAME, "--ws", url, "--pid", str(os.getpid())],
                           capture_output=True, text=True, timeout=110)
        if r.returncode == 75:
            return (r.stdout or r.stderr).strip() or "окно «Разрешить» умершего демона не убрано"
        if r.returncode != 0:
            log(f"allow before-connect rc={r.returncode}: {(r.stderr or r.stdout).strip()[-300:]}")
        allow_sweep.write_wait(NAME, os.getpid(), url)
    return None


def _allow_after_death():
    """Демон выходит, не дождавшись «Разрешить»: снять своё окно в Chrome (allow_sweep after-death)."""
    try:
        import subprocess, allow_sweep
        rec = allow_sweep.read_wait(NAME)
        if not rec or rec.get("pid") != os.getpid():
            return
        for _sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(_sig, signal.SIG_IGN)   # уборка короткая; второй SIGTERM не должен её оборвать
        log("exiting before «Разрешить» was answered -> cancelling own prompt (allow_sweep after-death)")
        r = subprocess.run(["/usr/bin/python3", "-I", SWEEP_PY, "after-death", "--name", NAME,
                            "--pid", str(os.getpid()), "--ws", rec.get("ws", "")],
                           capture_output=True, text=True, timeout=180)
        log(f"after-death rc={r.returncode} {(r.stdout or r.stderr).strip()[-300:]}")
    except Exception as e:
        log(f"after-death: {e}")


def _early_term(signum, frame):
    # SIGTERM/SIGHUP пока ждём рукопожатия (обработчики цикла ставятся после start): выйти через finally,
    # чтобы pid-файл не оставался от мёртвого процесса.
    raise KeyboardInterrupt


if __name__ == "__main__":
    if already_running():
        print(f"daemon already running on {SOCK}", file=sys.stderr)
        sys.exit(0)
    for _sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(_sig, _early_term)
    open(LOG, "w").close()
    open(PID, "w").write(str(os.getpid()))
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        log(f"fatal: {e}")
        sys.exit(1)
    finally:
        if OWNER_CHROME:
            _allow_after_death()
        stop_remote()
        try: os.unlink(PID)
        except FileNotFoundError: pass
