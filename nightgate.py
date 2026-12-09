"""Ночной предохранитель Chrome владельца (18.11.2026).

Владелец 18.11: «их вобще надо на ночь переносить, нахера они мне в рабочее время за моим компом».
Профиль default (его Chrome, CDP :9222) днём, с 07:00 до 23:00 America/Toronto, отдан ему.
Днём отбиваем кодом 75 (EX_TEMPFAIL):
  * BU_AGENT из списка кронов (CRON_AGENT_RX) — всегда, даже из сессии агента;
  * скрипт без агентской сессии и без терминала — крон/таймер/сервис;
  * агентскую сессию, разосланную оркестратором (tmux-spawn, osmozg-front), без явной ручной причины
    в BH_OWNER_WHY («по его команде», «по его просьбе», вход в кабинет, 3DS, SMS-код, 2FA).
Проходят: ночь; чужой Chrome (BU_NAME≠default или BU_CDP_WS не на :9222); человек в терминале;
интерактивный агент (окно на экране владельца, его Telegram-канал); агент по прямой команде владельца; пассивное чтение уже открытой вкладки (PASSIVE_WHY_RX).
С 08.12: владелец трогал мышь/клавиатуру < 10 мин назад (owner_present) — закрыто всем агентам днём и ночью.
С 09.12: так же, пока он на встрече — камера/микрофон у браузера по pw-dump или захват микрофона RUNNING (in_meeting).
Отбитые попытки пишутся в ~/.local/state/browser-harness/night-gate.log.

Вызовы: `python3 nightgate.py` (обёртка ~/.local/bin/browser-harness, код 0/75),
run.py main() до ensure_daemon(), helpers._send() для скриптов, импортирующих helpers напрямую.
"""
import datetime as _dt
import os
import re
import sys
from pathlib import Path

TZ = "America/Toronto"
NIGHT_FROM, NIGHT_TO = 23, 7          # окно автоматики: 23:00–07:00
EXIT_CODE = 75
LOG = Path(os.environ.get("HOME", "/home/llm")) / ".local/state/browser-harness/night-gate.log"

# BU_AGENT кронов и фоновых прогонов, которые ходили в Chrome владельца (/tmp/bu-default.log, 18.11)
CRON_AGENT_RX = re.compile(
    r"^(test-cron|cron[-_].*|night[-_].*|mmix-fb-.*|omni-.*|threads-.*|li-.*|linkedin-.*|gsc-.*|ohc-fb-.*"
    r"|meta-monitor.*|messenger-crm.*|mmix-comment.*|lead-social.*|ck-fb-.*|irs-mail.*|x-daily.*|owner-social.*"
    r"|contra-night)$",
    re.I)
# 05.12 (инцидент contra-night 03.12): ночной проход Contra из очереди агентов стартовал днём 11:33, а его BH_OWNER_WHY
# («Google-вход», «по команде фронта») проходил как ручная задача владельца. BU_AGENT=contra-night днём — всегда 75.
# ручная задача по прямой команде владельца
MANUAL_WHY_RX = re.compile(
    r"по\s+(его\s+)?(прямой\s+)?(команд|просьб)\w*|по\s+(команде|просьбе)\s+владельца|владел\w*\s+(сам\s+)?(попросил|велел|сказал)"
    r"|\bвход(а|ом|е)?\b|\bвойти\b|\b3-?d\s*s(ecure)?\b|\b3ds\b|\bsms\b|\bсмс\b|\b2fa\b",
    re.I)
# пассивно: читает уже открытую вкладку, вкладок не открывает и не навигирует (каждые 5 мин, работает только днём)
PASSIVE_WHY_RX = re.compile(r"^rbc-statements-pull:")
# интерактивный агент: окно терминала на экране владельца (logind session-*.scope), его Telegram-канал,
# удалённое управление — с ним говорит сам владелец. Разосланные оркестратором (tmux-spawn-*, osmozg-front-*) — нет.
INTERACTIVE_RX = re.compile(r"^(session-\w+\.scope|telegram-channel\.service|claude-rc\.service|claude-term-ttyd\.service)$")
# живой коннектор владельца: ChatGPT зовёт инструмент, когда владелец сам пишет в чат (18.11 17:02 отбит зря)
OWNER_LIVE = {("chatgpt-browser-mcp.service", "chatgpt-mcp")}
AGENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "GEMINI_CLI", "CODEX_THREAD_ID")


def now_local():
    try:
        from zoneinfo import ZoneInfo
        return _dt.datetime.now(ZoneInfo(TZ))
    except Exception:
        return _dt.datetime.now()


def is_night(t=None):
    h = (t or now_local()).hour
    return h >= NIGHT_FROM or h < NIGHT_TO


def owner_profile(env=os.environ):
    if env.get("BU_NAME", "default") != "default":
        return False
    ws = env.get("BU_CDP_WS", "")
    return not ws or ":9222" in ws


def _in_agent(env):
    return any(env.get(k) for k in AGENT_ENV) or any(k.startswith("CODEX_") for k in env)


def _has_tty():
    try:
        fd = os.open("/dev/tty", os.O_RDWR)
        os.close(fd)
        return True
    except OSError:
        return False


def _unit():
    try:
        for ln in open("/proc/self/cgroup"):
            m = re.search(r"/([^/]+\.(service|scope))\s*$", ln.strip())
            if m:
                return m.group(1)
    except OSError:
        pass
    return ""


DESK_HOLD = Path(os.environ.get("HOME", "/home/llm")) / ".local/state/browser-harness/owner-at-desk"


def desk_hold():
    """26.11 23:15 владелец: «я пытаюсь поработать за компом, ты там гоняешь этот Ads Manager».
    Файл owner-at-desk с unix-временем «до» закрывает его Chrome для всех агентов и кронов, днём и ночью."""
    try:
        until = float(DESK_HOLD.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return ""
    import time as _t
    if until <= _t.time():
        return ""
    return _dt.datetime.fromtimestamp(until).strftime("%d.%m %H:%M")


PRESENT_S = int(os.environ.get("BH_OWNER_PRESENT_S", "600"))


def idle_ms():
    """Сколько мс владелец не трогал мышь и клавиатуру на своём экране :0 (XScreenSaver). Нет доступа к X — None."""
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


# 09.12: признак встречи. 14:54 агент взял его Chrome посреди видеовстречи — мышь он не трогал, простой > 10 мин
# («щаа встреча нетрогай барзуер!!!!»). Камера или микрофон отданы браузеру/звонилке = он на встрече, Chrome закрыт
# как при работе мышью. /dev/video0 открывает сам pipewire (PID 1515) для любого клиента, и для нашего записывателя
# MeetMind, — fuser видит только pipewire и не говорит, кто взял камеру; смотрим узлы
# pipewire (pw-dump): Video/Source или Audio/Source в state running со ссылкой на поток браузера; запасной признак —
# захват микрофона RUNNING в /proc/asound. Пути и команда — атрибуты модуля, тесты их подменяют.
PW_DUMP_CMD = ["pw-dump"]
PW_DUMP_TIMEOUT = 3
ASOUND_CAPTURE_GLOB = "/proc/asound/card*/pcm*c/sub*/status"   # захват микрофона: «state: RUNNING»
UVC_IFACE_GLOB = "/sys/bus/usb/devices/*:*"                     # запас без pipewire: поток UVC = bAlternateSetting > 0
VIDEO_DEV_GLOB = "/dev/video*"
PROC_DIR = "/proc"
VIDEO_IDLE_HOLDERS = {"pipewire", "wireplumber", "pipewire-media-session", "pipewire-media"}
# кто забирает камеру/микрофон на встрече: браузеры (Meet, Zoom в браузере) и звонилки. Наши записыватели
# (meetmind gst-launch, pw-record) сюда не входят — забытая запись не держит Chrome по камере.
MEETING_APP_RX = re.compile(
    r"chrom|google chrome|firefox|brave|edge|opera|vivaldi|zoom|teams|skype|slack|discord|telegram|signal|webex|whatsapp",
    re.I)


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _pw_objects():
    """Объекты pw-dump или None (pipewire недоступен)."""
    import json
    import subprocess
    try:
        out = subprocess.run(PW_DUMP_CMD, capture_output=True, text=True, timeout=PW_DUMP_TIMEOUT).stdout
        objs = json.loads(out)
        return objs if isinstance(objs, list) else None
    except Exception:
        return None


def pw_meeting(objs=None):
    """{"камера": [приложения], "микрофон": [...]}: работающий Video/Source или Audio/Source, связанный с работающим
    потоком захвата браузера/звонилки. None — pw-dump не ответил."""
    objs = _pw_objects() if objs is None else objs
    if objs is None:
        return None
    nodes, clients = {}, {}
    for o in objs:
        t = o.get("type", "")
        if t.endswith(":Node"):
            nodes[o.get("id")] = o.get("info") or {}
        elif t.endswith(":Client"):
            clients[o.get("id")] = (o.get("info") or {}).get("props") or {}
    found = {}
    for o in objs:
        if not o.get("type", "").endswith(":Link"):
            continue
        li = o.get("info") or {}
        src, dst = nodes.get(li.get("output-node-id")), nodes.get(li.get("input-node-id"))
        if not src or not dst or li.get("state") in ("error", "unlinked"):
            continue
        sc = (src.get("props") or {}).get("media.class", "")
        dp = dst.get("props") or {}
        if not dp.get("media.class", "").startswith("Stream/Input/"):
            continue
        if src.get("state") != "running" or dst.get("state") != "running":
            continue
        kind = "камера" if sc.startswith("Video/Source") else "микрофон" if sc.startswith("Audio/Source") else ""
        if not kind:
            continue                                   # монитор колонок и прочее — не встреча
        cp = clients.get(dp.get("client.id"), {})
        names = [dp.get("application.name"), dp.get("application.process.binary"), dp.get("node.name"),
                 cp.get("application.name"), cp.get("application.process.binary")]
        app = next((x for x in names if x and MEETING_APP_RX.search(str(x))), "")
        if app and app not in found.setdefault(kind, []):
            found[kind].append(app)
    return {k: v for k, v in found.items() if v}


def mic_capturing():
    """Какое-то приложение пишет микрофон: в /proc/asound/card*/pcm*c/sub*/status стоит state: RUNNING."""
    import glob
    for st in sorted(glob.glob(ASOUND_CAPTURE_GLOB)):
        if re.search(r"^state:\s*RUNNING\b", _read(st), re.M):
            m = re.search(r"(card\d+)/pcm", st)
            return m.group(1) if m else st          # card1
    return ""


def _uvc_streaming():
    import glob
    for d in sorted(glob.glob(UVC_IFACE_GLOB)):
        if _read(d + "/bInterfaceClass").strip() == "0e" and _read(d + "/bInterfaceSubClass").strip() == "02":
            alt = _read(d + "/bAlternateSetting").strip()
            if alt.isdigit() and int(alt) > 0:
                return "поток " + d.rsplit("/", 1)[-1]
    return ""


def _video_holder():
    """/dev/video* открыт процессом кроме pipewire и его менеджера (камера напрямую, без pipewire)."""
    import glob
    devs = set(glob.glob(VIDEO_DEV_GLOB))
    if not devs:
        return ""
    for pd in glob.glob(PROC_DIR + "/[0-9]*"):
        comm = _read(pd + "/comm").strip()
        if comm in VIDEO_IDLE_HOLDERS:
            continue
        try:
            fds = os.listdir(pd + "/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                tgt = os.readlink(f"{pd}/fd/{fd}")
            except OSError:
                continue
            if tgt in devs:
                return f"{tgt} держит {comm or '?'} {pd.rsplit('/', 1)[-1]}"
    return ""


def in_meeting():
    """«на встрече (камера/микрофон: …)» или ''. BH_OWNER_MEETING=0 выключает признак."""
    if os.environ.get("BH_OWNER_MEETING", "1") == "0":
        return ""
    pw = pw_meeting()
    parts = []
    if pw is not None:
        for kind, label in (("камера", "камера у"), ("микрофон", "микрофон у")):
            if pw.get(kind):
                parts.append(f"{label} {', '.join(pw[kind])}")
    elif _uvc_streaming():                             # pipewire не ответил — смотрим поток камеры в ядре
        parts.append(f"камера включена ({_uvc_streaming()})")
    held = _video_holder()
    if held:
        parts.append(f"камера: {held}")
    mic = mic_capturing()
    if mic and not (pw or {}).get("микрофон"):
        parts.append(f"микрофон пишет ({mic})")
    if not parts:
        return ""
    return "на встрече (камера/микрофон: " + "; ".join(parts) + ")"


def owner_present():
    """08.12 22:14 владелец голосом: «я не могу за своим компом работать… миллион агентов, которым всем нужен мой
    браузер». Трогал мышь или клавиатуру меньше PRESENT_S (10 мин) назад — он за компьютером: его Chrome закрыт
    для всех агентов и кронов, днём и ночью, с любой причиной; пускаем только его самого и окна на его экране.
    Агенты двигают курсор только событиями страницы (BH_HUMAN_CURSOR=cdp), поэтому их ввод его присутствием не считается."""
    # 09.12: на видеовстрече он мышь не трогает — камера или микрофон в работе тоже значат «он за компьютером»
    meet = in_meeting()
    if meet:
        return meet
    v = idle_ms() if PRESENT_S > 0 else None
    if v is not None and v < PRESENT_S * 1000:
        return f"трогал мышь/клавиатуру {v // 1000} с назад"
    return ""


def decide(env=os.environ, t=None, tty=None, unit=None):
    """(пускать?, причина)."""
    if not owner_profile(env):
        return True, "не Chrome владельца"
    hold = desk_hold()
    present = "" if hold else owner_present()
    if hold or present:
        u = unit if unit is not None else _unit()
        if not _in_agent(env) and (tty if tty is not None else _has_tty()):
            return True, "человек в терминале"
        # 08.12: агент в окне на его экране работает по его слову — пускаем и с BH_OWNER_WHY
        # («даже агент, который я запускаю, не может работать»)
        if INTERACTIVE_RX.match(u):
            return True, "интерактивный агент владельца"
        if ((unit if unit is not None else _unit()), env.get("BU_AGENT", "")) in OWNER_LIVE:
            return True, "живой коннектор владельца (его ChatGPT)"
        if hold:
            return False, f"владелец за компьютером, Chrome закрыт для агентов до {hold}"
        wait = ("встреча не кончится (камера и микрофон выключатся)" if present.startswith("на встрече")
                else f"он не отойдёт на {PRESENT_S // 60} мин")
        return False, (f"владелец за компьютером ({present}); его Chrome занимать нельзя, пока {wait}. "
                       "Без его логина — tanya-harness (Chrome Тани); его кабинет — повторить позже")
    if is_night(t):
        return True, "ночь"
    agent = env.get("BU_AGENT", "")
    why = env.get("BH_OWNER_WHY", "")
    if ((unit if unit is not None else _unit()), agent) in OWNER_LIVE:
        return True, "живой коннектор владельца (его ChatGPT)"
    if agent and CRON_AGENT_RX.match(agent):
        return False, f"BU_AGENT={agent} в списке кронов"
    if why and PASSIVE_WHY_RX.match(why) and not agent:
        return True, "пассивное чтение открытой вкладки"
    if _in_agent(env):
        if why and MANUAL_WHY_RX.search(why):
            return True, "ручная задача по команде владельца"
        if INTERACTIVE_RX.match(unit if unit is not None else _unit()):
            return True, "интерактивный агент владельца (окно на экране / Telegram)"
        return False, "агент без прямой команды владельца в BH_OWNER_WHY"
    if tty if tty is not None else _has_tty():
        return True, "человек в терминале"
    return False, "крон/таймер без ручной задачи"


def check(exit_on_block=True):
    ok, reason = decide()
    if ok:
        return True
    env = os.environ
    who = env.get("BU_AGENT") or env.get("CLAUDE_CODE_SESSION_ID") or _unit() or f"ppid {os.getppid()}"
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write("\t".join([now_local().strftime("%F %T"), "BLOCK75", who, _unit() or "-", reason,
                               (env.get("BH_OWNER_WHY") or "-")[:160].replace("\t", " ")]) + "\n")
    except OSError:
        pass
    sys.stderr.write(
        f"browser-harness: Chrome владельца закрыт для автоматики (он за компьютером или день 07:00–23:00 {TZ}), код {EXIT_CODE}.\n"
        f"  Причина: {reason}.\n"
        "  Кроны и таймеры — только в окне 23:00–07:00 (osmozg-control timer-every <таймер> '<OnCalendar>').\n"
        "  Ручная задача по прямой команде владельца: BH_OWNER_WHY=\"<кабинет и зачем> — по его команде\".\n"
        "  Без его логина → tanya-harness (Chrome Тани) или агентский Chrome :9333.\n")
    if exit_on_block:
        raise SystemExit(EXIT_CODE)
    return False


if __name__ == "__main__":
    check()
