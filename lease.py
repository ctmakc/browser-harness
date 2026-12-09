"""Аренда Chrome владельца на уровне задачи (26.11.2026).

Владелец 26.11 23:16: «один агент в фейсбуке посты делает, другой дёргает ads manager… это трэш,
раздублитесь, договоритесь друг с другом». Замок flock /tmp/bu-default.lock держит только один вызов,
между вызовами агенты вклинивались друг другу, и их вкладки и окна перемешивались.

Правило: Chrome владельца (BU_NAME=default, CDP :9222) в каждый момент у одной задачи.
  * Первый вызов browser-harness берёт аренду: кто (держатель), зачем (BH_OWNER_WHY), с какого времени.
  * Каждый вызов держателя продлевает аренду; без вызовов она живёт LEASE_IDLE (10 мин) и снимается сама.
    Пока вызов держателя идёт (его PID жив), аренда не стареет.
  * finish_task() снимает аренду сразу.
  * Держатель молчит HANDOFF_IDLE (3 мин, BH_LEASE_HANDOFF_IDLE) без вызовов браузера, а в очереди ждут —
    аренда уходит первому в очереди сама (29.11, владелец: «нахуя ждать 20 мин??!!»). Вкладку держателя
    не трогаем: снимается только запись аренды, Chrome и его вкладки остаются как были. Следующий вызов
    бывшего держателя встаёт в очередь и узнаёт из кода 75, что аренда ушла за простой.
  * Держит крон/таймер, а в очереди ждут: через TIMER_GRACE (150 с) без его вызова аренда уходит очереди
    (иначе таймер с проходом каждые 5 мин держит Chrome вечно).
  * Предел держания (BH_LEASE_HOLD_CAP, 10 мин; 30.11 — только таймер и 15 мин, 05.12 — любой держатель и 10 мин):
    держит кто угодно, крон, таймер или агент, дольше 10 мин подряд, а в очереди ждут — аренда уходит первому в
    очереди после его текущего вызова (идущий вызов не прерываем), его следующий вызов встаёт в конец очереди.
    05.12 00:01–00:29 gsc-request-indexing и 04.12 23:24–23:37 mmix-ad-comments делали вызов за вызовом,
    уступка за простой не срабатывала, агенты и omni-tiktok стояли в очереди. Иначе таймер с шагами чаще 150 с держит Chrome весь прогон
    (29–30.11: gsc-request-indexing 23:54–00:39, 58 вызовов; gsc-validate-night дважды 75, Messenger без проходов).
  * Остальные встают в очередь: агенты ждут до BH_LEASE_WAIT сек (90), кроны и таймеры — до 10 мин, но не дольше
    своего BU_LOCK_WAIT (27.11, фронт: таймеры на 75 писали инциденты); не дождались — код 75 и строка «занято: кем, зачем, до скольки, ваше место в очереди».
    Очередь — те, кто ждёт прямо сейчас (живой PID), по порядку прихода; ушедший теряет место.
  * Человек в терминале и живой коннектор владельца (его ChatGPT) аренду не берут и не ждут.
Журнал: ~/.local/state/browser-harness/lease.log (взятие, продление не пишется, снятие и отказы).

Держатель задачи: BH_LEASE_HOLDER → TERM_HUB_NAME → сессия агента (CLAUDE_CODE_SESSION_ID / CODEX_THREAD_ID)
→ BU_AGENT → юнит systemd → ppid. Субагенты одной сессии — одна задача.

CLI: python3 lease.py status [--json] | acquire --pid N | done --pid N | release [--force] [--why …] | sweep
  sweep — снять просроченное без взятия аренды; обёртка зовёт его первым у каждого вызова, до ворот с кодом 75.
"""
import datetime as _dt
import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("HOME", "/home/llm"))
STATE = HOME / ".local/state/browser-harness"
LOG = STATE / "lease.log"
LEASE_IDLE = int(os.environ.get("BH_LEASE_IDLE", "600"))      # 10 мин простоя — аренда снимается
QUEUE_CAP = int(os.environ.get("BH_LEASE_QUEUE_CAP", "2"))     # 08.12: агентов в очереди не больше 2
try:                                                           # 3 мин без вызова при ждущих — аренда уходит очереди
    HANDOFF_IDLE = max(1, int(float(os.environ.get("BH_LEASE_HANDOFF_IDLE", "180"))))
except ValueError:
    HANDOFF_IDLE = 180
try:                                                           # любой держатель дольше 10 мин подряд при ждущих — аренда уходит очереди
    HOLD_CAP = max(1, int(float(os.environ.get("BH_LEASE_HOLD_CAP", "600"))))
except ValueError:
    HOLD_CAP = 600
TIMER_GRACE = 150                                              # крон/таймер уступает ждущим после 150 с без вызова (паузы grocery до 120 с)
UNIT_WAIT = int(os.environ.get("BH_LEASE_UNIT_WAIT", "600"))                                               # кроны и таймеры ждут до 10 мин (или своего BU_LOCK_WAIT)
AGENT_WAIT = 90                                                # агенты по умолчанию ждут 90 с
EXIT_BUSY = 75                                                 # EX_TEMPFAIL, как у nightgate и flock
POLL = 2.0
TZ = "America/Toronto"

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _now_local(ts=None):
    try:
        from zoneinfo import ZoneInfo
        return _dt.datetime.fromtimestamp(ts if ts is not None else time.time(), ZoneInfo(TZ))
    except Exception:
        return _dt.datetime.fromtimestamp(ts if ts is not None else time.time())


def _hm(ts):
    return _now_local(ts).strftime("%H:%M")


def _paths(env=os.environ):
    name = env.get("BU_NAME", "default")
    return STATE / f"lease-{name}.json", STATE / f"lease-{name}.lock"


def applies(env=os.environ):
    """Аренда только для Chrome владельца: профиль default и CDP на :9222 (или без BU_CDP_WS)."""
    if env.get("BU_NAME", "default") != "default":
        return False
    ws = env.get("BU_CDP_WS", "")
    return not ws or ":9222" in ws


def _unit():
    try:
        for ln in open("/proc/self/cgroup"):
            m = re.search(r"/([^/]+\.(service|scope))\s*$", ln.strip())
            if m:
                return m.group(1)
    except OSError:
        pass
    return ""


def _in_agent(env):
    return any(env.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "GEMINI_CLI", "CODEX_THREAD_ID")) \
        or any(k.startswith("CODEX_") for k in env)


def _has_tty():
    try:
        fd = os.open("/dev/tty", os.O_RDWR)
        os.close(fd)
        return True
    except OSError:
        return False


def exempt(env=os.environ):
    """Владелец сам: человек в терминале без агента, его живой ChatGPT-коннектор."""
    try:
        import nightgate
        if (_unit(), env.get("BU_AGENT", "")) in getattr(nightgate, "OWNER_LIVE", set()):
            return "живой коннектор владельца"
    except Exception:
        pass
    if not _in_agent(env) and not env.get("BU_AGENT") and _has_tty():
        return "человек в терминале"
    return ""


def holder(env=os.environ):
    """(id, имя для людей). id одинаков у всех вызовов одной задачи."""
    if env.get("BH_LEASE_HOLDER"):
        return "h:" + env["BH_LEASE_HOLDER"], env["BH_LEASE_HOLDER"]
    if env.get("TERM_HUB_NAME"):
        return "t:" + env["TERM_HUB_NAME"], env["TERM_HUB_NAME"]
    for k, tag in (("CLAUDE_CODE_SESSION_ID", "claude"), ("CODEX_THREAD_ID", "codex")):
        if env.get(k):
            name = env.get("BU_AGENT") or f"{tag} {env[k][:8]}"
            return f"s:{env[k]}", name
    if env.get("BU_AGENT"):
        return "a:" + env["BU_AGENT"], env["BU_AGENT"]
    u = _unit()
    if u and not u.startswith("session-"):
        return "u:" + u, u
    return f"p:{os.getppid()}", f"ppid {os.getppid()}"


def is_waiter_patient(env=os.environ):
    """Сколько ждать в очереди: BH_LEASE_WAIT; агент — 90 с; крон/таймер — min(600, BU_LOCK_WAIT)."""
    if "BH_LEASE_WAIT" in env:
        try:
            return float(env["BH_LEASE_WAIT"])
        except ValueError:
            pass
    if _in_agent(env):
        return float(AGENT_WAIT)
    # 27.11 фронт: таймеры на 75 писали инциденты (li-grocery, owner-social-li) — ждут в очереди до 10 мин,
    # но не дольше своего BU_LOCK_WAIT: скрипты задают его под внешний timeout (fb_page_graph: 120 при timeout 240).
    try:
        return float(min(UNIT_WAIT, float(env.get("BU_LOCK_WAIT", UNIT_WAIT))))
    except ValueError:
        return float(UNIT_WAIT)


def _boot_time():
    try:
        for line in open("/proc/stat"):
            if line.startswith("btime "):
                return float(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0.0


def _boot_id():
    try:
        return open("/proc/sys/kernel/random/boot_id").read().strip()
    except OSError:
        return ""


def _proc(pid):
    """(время старта в тиках с загрузки, cmdline) процесса или None — процесса нет."""
    try:
        stat = open(f"/proc/{int(pid)}/stat").read()
        start = int(stat.rsplit(")", 1)[1].split()[19])
        cmd = open(f"/proc/{int(pid)}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace").strip()
        return start, cmd[:300]
    except (OSError, ValueError, IndexError):
        return None


def _stamp(pid):
    """Отпечаток процесса для записи в очередь/аренду: номер загрузки, время старта, cmdline."""
    pr = _proc(pid) if pid else None
    return {"boot": _boot_id(), "pstart": pr[0] if pr else None, "pcmd": pr[1] if pr else ""}


def _alive(pid, mark=None):
    """Жив ли процесс записи. mark — отпечаток _stamp(): другой номер загрузки, другое время старта или
    другой cmdline значат, что номер достался чужому процессу (28.11 bh-lease-stale-waiter: после
    перезагрузки 27.11 23:41 pid 25079 ожидающего mmix-ad-comments занял поток node, os.kill его
    находил, мёртвая запись держала очередь Chrome владельца, все задачи получали 75)."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except (PermissionError, ValueError, TypeError):
        return True
    # поток (Tgid != pid) живым процессом не считаем: os.kill по номеру потока тоже проходит
    try:
        for line in open(f"/proc/{int(pid)}/status"):
            if line.startswith("Tgid:"):
                if int(line.split()[1]) != int(pid):
                    return False
                break
    except (OSError, ValueError):
        pass
    if mark:
        if mark.get("boot") and mark["boot"] != _boot_id():
            return False
        pr = _proc(pid)
        if pr and mark.get("pstart") is not None and pr[0] != mark["pstart"]:
            return False
        # cmdline — запасная сверка, когда времени старта нет: pid + время старта однозначны в пределах
        # загрузки, а cmdline того же процесса меняется после exec
        if pr and mark.get("pstart") is None and mark.get("pcmd") and pr[1] != mark["pcmd"]:
            return False
    return True


def _fresh(entry):
    """Запись заведена в эту загрузку машины (иначе её процесс точно умер): по номеру загрузки, у старых
    записей без него — по времени заведения против времени загрузки."""
    if entry.get("boot"):
        return entry["boot"] == _boot_id()
    return float(entry.get("since") or 0) >= _boot_time()


def _waiter_alive(w):
    return bool(w.get("pid")) and _fresh(w) and _alive(w["pid"], w)


def _active_alive(lease, p):
    return _alive(p, (lease.get("active_marks") or {}).get(str(p)))


def _mark_active(lease, pid):
    marks = lease.setdefault("active_marks", {})
    marks[str(pid)] = _stamp(pid)
    for k in [k for k in marks if int(k) not in lease.get("active", [])]:
        marks.pop(k, None)


def _log(event, st, extra=""):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write("\t".join([_now_local().strftime("%F %T"), event, st.get("name", "-"),
                               (st.get("why") or "-")[:160].replace("\t", " ").replace("\n", " "),
                               extra or "-"]) + "\n")
    except OSError:
        pass


class _Locked:
    def __init__(self, env=os.environ):
        self.path, self.lock = _paths(env)

    def __enter__(self):
        STATE.mkdir(parents=True, exist_ok=True)
        self.fd = open(self.lock, "a+")
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        try:
            self.st = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.st = {}
        self.st.setdefault("queue", [])
        return self

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.st, ensure_ascii=False, indent=1))
        os.replace(tmp, self.path)

    def __exit__(self, *exc):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        self.fd.close()
        return False


def _expire(st, now):
    """Снять просроченную аренду и выкинуть ушедших из очереди. True — что-то поменялось."""
    changed = False
    lease = st.get("lease")
    if lease and not _fresh(lease):                # аренда из прошлой загрузки: её процессов нет
        _log("RELEASE", lease, f"запись до загрузки машины, держал с {_hm(lease.get('since', now))}")
        st["lease"], lease, changed = None, None, True
    if lease:
        lease["active"] = [p for p in lease.get("active", []) if _active_alive(lease, p)]
        waiting = any(_waiter_alive(w) and w["id"] != lease["id"] for w in st["queue"])
        kind = _kind(lease)
        grace = _handoff_after(lease)
        if not lease["active"] and waiting and now - lease.get("last", 0) >= grace:
            # 27.11 00:10: таймер academl-comment-dm продлевал аренду каждым проходом и держал Chrome час,
            # агенты в очереди не дожидались. Проход таймера закончен — уступает очереди.
            # 29.11 21:54–22:03: агент upmove-dns-resend-1129 держал Chrome без вызовов, пока ждал владельца,
            # агент книг стоял в очереди 9 мин. Агент без вызовов HANDOFF_IDLE при ждущих — тоже уступает.
            # Вкладку держателя не закрываем: снимается только запись аренды.
            nxt = next((w["name"] for w in st["queue"] if _waiter_alive(w) and w["id"] != lease["id"]), "-")
            who = "таймер" if kind == "timer" else "держатель"
            _log("RELEASE", lease, f"{who} уступил очереди: {grace} с без вызова (последний "
                                   f"{_hm(lease.get('last', now))}), держал с {_hm(lease.get('since', now))}, "
                                   f"вызовов {lease.get('calls', 0)}, следующий {nxt}")
            st["handed_off"] = {"id": lease["id"], "name": lease["name"], "at": now,
                                "idle": round(now - lease.get("last", now)), "to": nxt}
            st["lease"] = None
            changed = True
        elif not lease["active"] and waiting and now - lease.get("since", now) >= HOLD_CAP:
            # 29–30.11: gsc-request-indexing держал Chrome 23:54–00:39 (58 вызовов, паузы меньше 150 с), ждущие
            # получали 75. Таймер дольше HOLD_CAP подряд при ждущих отдаёт Chrome после текущего шага (идущий
            # вызов не трогаем: active пуст), его следующий вызов встаёт в конец очереди.
            nxt = next((w["name"] for w in st["queue"] if _waiter_alive(w) and w["id"] != lease["id"]), "-")
            # 05.12: предел для любого держателя — агент, который опрашивает страницу каждые 16 с, тоже держал
            # Chrome без конца (upmove 29.11, yt-studio-night 00:12–01:01).
            who = "таймер" if kind == "timer" else "держатель"
            _log("RELEASE", lease, f"предел держания {_dur(HOLD_CAP)}: {who} держал с {_hm(lease.get('since', now))} "
                                   f"({_dur(now - lease.get('since', now))}), вызовов {lease.get('calls', 0)}, "
                                   f"отпущен после вызова, следующий {nxt}; {who} — в конец очереди")
            st["handed_off"] = {"id": lease["id"], "name": lease["name"], "at": now, "reason": "cap",
                                "held": round(now - lease.get("since", now)),
                                "idle": round(now - lease.get("last", now)), "to": nxt}
            st["lease"] = None
            changed = True
        elif not lease["active"] and now - lease.get("last", 0) >= LEASE_IDLE:
            due = lease.get("last", now) + LEASE_IDLE
            late = f", срок вышел в {_hm(due)}, снята при проверке в {_hm(now)}" if now - due >= 60 else ""
            _log("RELEASE", lease, f"простой {LEASE_IDLE // 60} мин, последний вызов {_hm(lease.get('last', now))}"
                                   f", держал с {_hm(lease.get('since', now))}{late}")
            st["lease"] = None
            changed = True
    q = [w for w in st["queue"] if _waiter_alive(w)]
    if len(q) != len(st["queue"]):
        for w in st["queue"]:
            if w not in q:
                _log("DROP", w, f"ожидающий ушёл или номер {w.get('pid')} занят чужим процессом")
        st["queue"], changed = q, True
    return changed


def _kind(lease):
    return lease.get("kind") or ("agent" if lease["id"][:2] in ("s:", "t:", "h:") else "timer")


def _handoff_after(lease):
    """Сколько секунд без вызова держатель держит Chrome при ждущих в очереди."""
    return min(TIMER_GRACE, HANDOFF_IDLE) if _kind(lease) == "timer" else HANDOFF_IDLE


def _queue_release_at(lease, now):
    """Когда аренда уйдёт очереди, если держатель не продолжит: простой или предел держания таймера."""
    t = lease.get("last", now) + _handoff_after(lease)
    t = min(t, max(lease.get("since", now) + HOLD_CAP, now))
    return t


def _dur(sec):
    sec = max(0, int(sec))
    return f"{sec // 60} мин {sec % 60:02d} с" if sec >= 60 else f"{sec} с"


def sweep(env=os.environ):
    """Снять просроченную аренду и ушедших из очереди без взятия аренды (29.11, инцидент bh-lease-idle-hold-1129).

    Срок простоя проверяли только acquire() и status(): аренду снимал следующий, кто её просит. Ворота перед
    арендой (ночной предохранитель днём, ожидание «Разрешить» ночью) отбивают вызовы кодом 75 раньше acquire(),
    и 29.11 аренда mmix-ad-comments (последний вызов 00:45) провисела в lease-default.json до 03:00, пока её
    не спросили. Обёртка зовёт sweep первой строкой у каждого вызова, до всех ворот. True — что-то сняли."""
    if not applies(env):
        return False
    with _Locked(env) as L:
        if _expire(L.st, time.time()):
            L.save()
            return True
    return False


def _handed_text(st, me_id, now):
    """Строка для бывшего держателя: почему его аренда ушла очереди (простой или предел держания)."""
    s = ""
    ho = st.get("handed_off") or {}
    if ho.get("id") == me_id and now - ho.get("at", 0) < 3600 and ho.get("reason") == "cap":
        s += (f"browser-harness: ваша аренда Chrome владельца ушла очереди в {_hm(ho['at'])}: задача держала "
              f"{_dur(ho.get('held', 0))} подряд при ждущих (предел {_dur(HOLD_CAP)}); ваши вызовы теперь в конце очереди.\n")
    elif ho.get("id") == me_id and now - ho.get("at", 0) < 3600:
        s += (f"browser-harness: ваша аренда Chrome владельца ушла очереди в {_hm(ho['at'])} после "
              f"{_dur(ho.get('idle', 0))} без вызовов (вкладка ваша осталась открытой); вы встали в очередь.\n")
    return s


def busy_text(st, me_id, now):
    lease = st["lease"]
    waiting = [w["name"] for w in st["queue"] if w["id"] != me_id]
    queued = any(w["id"] != lease["id"] for w in st["queue"])
    if lease.get("active"):
        free = (f"сейчас идёт его вызов, после него при ждущих в очереди аренда уйдёт очереди через "
                f"{_dur(_handoff_after(lease))} простоя")
        if queued:
            free += f" или сразу, если он держит дольше {_dur(HOLD_CAP)} (с {_hm(lease['since'] + HOLD_CAP)})"

    elif queued:
        free = f"уйдёт очереди в {_hm(_queue_release_at(lease, now))}, если он не продолжит"
    else:
        free = f"снимется сама в {_hm(lease.get('last', now) + LEASE_IDLE)}, если он не продолжит"
    s = _handed_text(st, me_id, now)
    s += (f"browser-harness: Chrome владельца занят задачей «{lease['name']}» ({lease.get('why') or 'без причины'}), "
         f"держит с {_hm(lease['since'])}, последний вызов {_hm(lease['last'])}; {free}, или раньше по finish_task(). "
         f"Код {EXIT_BUSY}.\n")
    if waiting:
        s += f"  Ещё ждут: {', '.join(waiting)}.\n"
    s += ("  Кроны и таймеры: на 75 тихо пропустить проход или повторить позже, без инцидента. Агентам: доделать другое и повторить вызов "
          "(дольше ждать: BH_LEASE_WAIT=<сек>); статус: python3 /home/llm/Developer/browser-harness/lease.py status\n")
    return s


def _owner_gate(env):
    """Причина отказа предохранителя nightgate (владелец за компьютером) или ''. Днём/ночью — только присутствие."""
    try:
        import nightgate
        if not (nightgate.desk_hold() or nightgate.owner_present()):
            return ""
        ok, reason = nightgate.decide(env)
        return "" if ok else reason
    except Exception:
        return ""


def _gate_blocks_lease(lease):
    """Держатель — не окно на экране владельца, а владелец за компьютером: аренду можно снять сразу."""
    try:
        import nightgate
        if not (nightgate.desk_hold() or nightgate.owner_present()):
            return False
        return not nightgate.INTERACTIVE_RX.match(lease.get("unit") or "-")
    except Exception:
        return False


def acquire(pid=None, env=os.environ, wait=None):
    """0 — аренда наша (взята или продлена), EXIT_BUSY — занято. pid — процесс вызова (жив = аренда не стареет)."""
    if not applies(env) or exempt(env):
        return 0
    me_id, me_name = holder(env)
    why = (env.get("BH_OWNER_WHY") or env.get("BU_AGENT") or "").strip()
    pid = int(os.getppid() if pid is None else pid)   # 0 — процесс не держит аренду живой (только продление)
    patient_cap = wait is None and "BH_LEASE_WAIT" not in env and not _in_agent(env)
    wait = is_waiter_patient(env) if wait is None else wait
    first_try = time.time()
    deadline = first_try + wait
    logged = False
    while True:
        now = time.time()
        gate_reason = _owner_gate(env)
        with _Locked(env) as L:
            st = L.st
            _expire(st, now)
            lease = st.get("lease")
            if gate_reason:
                # 08.12 22:14 владелец: агенты заняли его браузер. Он за компьютером — ни взять, ни продлить, ни ждать:
                # наша аренда снимается, место в очереди освобождается, код 75.
                if lease and lease["id"] == me_id:
                    _log("RELEASE", lease, f"владелец за компьютером: {gate_reason}")
                    st["lease"] = None
                st["queue"] = [w for w in st["queue"] if w["id"] != me_id]
                L.save()
                _log("BUSY75", {"name": me_name, "why": why}, f"владелец за компьютером: {gate_reason}")
                sys.stderr.write(f"browser-harness: {gate_reason}. Код {EXIT_BUSY}.\n")
                return EXIT_BUSY
            if lease and lease["id"] != me_id and _gate_blocks_lease(lease):
                # держит фоновый агент, а владелец за компьютером и Chrome просит он сам (окно на его экране)
                _log("RELEASE", lease, "владелец за компьютером: Chrome отдан его окну, держатель снят")
                st["lease"] = None
                lease = None
            if lease and lease["id"] == me_id:          # наша — продлеваем
                lease["last"] = now
                if pid and pid not in lease.get("active", []):
                    lease["active"] = sorted(set(lease.get("active", []) + [pid]))
                    _mark_active(lease, pid)
                lease["calls"] = lease.get("calls", 0) + 1
                if why and why != lease.get("why"):
                    lease["why"] = why
                st["queue"] = [w for w in st["queue"] if w["id"] != me_id]
                L.save()
                return 0
            # впереди в очереди — только те, кто ждёт прямо сейчас (живой PID); ушедшие место не блокируют
            ahead = []
            for w in st["queue"]:
                if w["id"] == me_id:
                    break
                if _waiter_alive(w):
                    ahead.append(w)
            if not lease and not ahead:                  # свободно и мы первые — берём
                st["lease"] = {"id": me_id, "name": me_name, "why": why, "since": now, "last": now,
                               "active": [pid] if pid else [], "calls": 1, "unit": _unit() or "-",
                               "kind": "agent" if _in_agent(env) else "timer", "boot": _boot_id()}
                if pid:
                    _mark_active(st["lease"], pid)
                if (st.get("handed_off") or {}).get("id") == me_id:
                    st.pop("handed_off", None)
                st["queue"] = [w for w in st["queue"] if w["id"] != me_id]
                L.save()
                _log("TAKE", st["lease"], f"ждал в очереди {now - first_try:.0f} с" if logged else "")
                return 0
            ho = st.get("handed_off") or {}
            if patient_cap and ho.get("id") == me_id and ho.get("reason") == "cap" and now - ho.get("at", 0) < 3600:
                # 05.12: таймер, отпущенный по пределу, ждёт возврата дольше обычных 10 мин — новый держатель тоже
                # может держать до предела плюс вызов; но не дольше своего BU_LOCK_WAIT (внешний timeout скрипта)
                try:
                    own = float(env.get("BU_LOCK_WAIT", UNIT_WAIT))
                except ValueError:
                    own = float(UNIT_WAIT)
                deadline = max(deadline, first_try + min(own, HOLD_CAP + 120))
                patient_cap = False
            timed_out = now >= deadline
            mine_pos = next((i for i, w in enumerate(st["queue"]) if w["id"] == me_id), None)
            if timed_out:                                # уходим — место в очереди освобождаем
                if mine_pos is not None:
                    st["queue"].pop(mine_pos)
            elif mine_pos is None and _in_agent(env) and QUEUE_CAP > 0 and \
                    sum(1 for w in st["queue"] if _waiter_alive(w)) >= QUEUE_CAP:
                # 08.12 22:14 владелец: «миллион агентов, которым всем нужен мой браузер». Очередь агентов не длиннее
                # QUEUE_CAP (2): третьему — сразу отказ с подсказкой, куда идти, без ожидания.
                L.save()
                _log("BUSY75", {"name": me_name, "why": why},
                     f"очередь полна ({QUEUE_CAP} ждут), держит {(lease or {}).get('name', '-')}")
                sys.stderr.write(
                    f"browser-harness: в Chrome владельца уже ждут {QUEUE_CAP} задачи — в очередь не ставлю, код {EXIT_BUSY}.\n"
                    "  Без его логина — tanya-harness (Chrome Тани) или агентский Chrome :9333; тяжёлое и публичное —\n"
                    "  hm-run / ssh hm-batch (Hostman, 8 ядер) или ssh aws-batch (AWS, 4 ядра). Его кабинет — повторить позже.\n")
                return EXIT_BUSY
            elif mine_pos is None:                       # ждём — встаём в конец, стоим, пока жив наш PID
                st["queue"].append({"id": me_id, "name": me_name, "why": why, "pid": pid or os.getpid(),
                                    "since": now, "seen": now, **_stamp(pid or os.getpid())})
            else:
                w = st["queue"][mine_pos]
                if w.get("pid") != (pid or os.getpid()) or not w.get("boot"):
                    w.update(_stamp(pid or os.getpid()))
                w.update(seen=now, pid=pid or os.getpid())
            L.save()
            who = (lease or (ahead[0] if ahead else {})).get("name", "-")
            if not logged:
                logged = True
                _log("WAIT" if wait > 0 else "BUSY75", {"name": me_name, "why": why},
                     f"держит {who}" + (f", жду до {wait:.0f} с" if wait > 0 else ", проход пропущен"))
            if timed_out:
                if wait > 0:
                    _log("BUSY75", {"name": me_name, "why": why}, f"не дождался за {deadline - first_try:.0f} с, держит {who}")
                if lease:
                    sys.stderr.write(busy_text(st, me_id, now))
                else:
                    sys.stderr.write(_handed_text(st, me_id, now) + f"browser-harness: Chrome владельца освобождается, первой в очереди ждёт задача "
                                     f"«{who}»; повторите вызов позже. Код {EXIT_BUSY}.\n")
                return EXIT_BUSY
        time.sleep(POLL)


def done(pid=None, env=os.environ):
    """Конец одного вызова: PID из активных убрать, отсчёт простоя — с этого момента."""
    if not applies(env):
        return 0
    me_id, _ = holder(env)
    pid = int(pid or os.getppid())
    with _Locked(env) as L:
        lease = L.st.get("lease")
        if lease and lease["id"] == me_id:
            lease["active"] = [p for p in lease.get("active", []) if p != pid and _active_alive(lease, p)]
            for k in [k for k in (lease.get("active_marks") or {}) if int(k) not in lease["active"]]:
                lease["active_marks"].pop(k, None)
            lease["last"] = time.time()
            L.save()
    return 0


def release(env=os.environ, force=False, why="finish_task"):
    """Снять аренду (свою; force — любую, для фронта). True — сняли."""
    if not applies(env):
        return False
    me_id, me_name = holder(env)
    with _Locked(env) as L:
        lease = L.st.get("lease")
        if not lease or (lease["id"] != me_id and not force):
            return False
        extra = f"{why}, держал с {_hm(lease['since'])}, вызовов {lease.get('calls', 0)}"
        if force and lease["id"] != me_id:
            extra += f", снял {me_name}"
        _log("RELEASE", lease, extra)
        L.st["lease"] = None
        L.save()
    return True


def snapshot(env=os.environ):
    """Состояние очереди для людей и для пульта: держатель, простой, ожидающие."""
    now = time.time()
    with _Locked(env) as L:
        if _expire(L.st, now):
            L.save()
        st = json.loads(json.dumps(L.st))
    lease = st.get("lease")
    snap = {"now": now, "handoff_idle": HANDOFF_IDLE, "lease_idle": LEASE_IDLE, "hold_cap": HOLD_CAP, "holder": None, "queue": [],
            "handed_off": st.get("handed_off")}
    if lease:
        idle = 0 if lease.get("active") else now - lease.get("last", now)
        queued = any(w["id"] != lease["id"] for w in st["queue"])
        due = None if lease.get("active") else (
            _queue_release_at(lease, now) if queued else lease.get("last", now) + LEASE_IDLE)
        snap["holder"] = {"name": lease["name"], "why": lease.get("why") or "", "kind": _kind(lease),
                          "since": lease.get("since"), "last": lease.get("last"), "calls": lease.get("calls", 0),
                          "call_running": bool(lease.get("active")), "idle_sec": round(idle),
                          "release_at": due, "release_reason": None if due is None else
                          ("очередь" if queued else "простой")}
    for w in st["queue"]:
        snap["queue"].append({"name": w["name"], "why": w.get("why") or "", "since": w.get("since"),
                              "wait_sec": round(now - w.get("since", now)), "pid": w.get("pid")})
    return snap


def status(env=os.environ):
    snap = snapshot(env)
    now = snap["now"]
    out = []
    try:
        import nightgate
        hold = nightgate.desk_hold() if hasattr(nightgate, "desk_hold") else ""
        if hold:
            out.append(f"Владелец за компьютером: Chrome закрыт для агентов до {hold}.")
    except Exception:
        pass
    h = snap["holder"]
    if h:
        if h["call_running"]:
            idle, until = "идёт его вызов", "держит, пока идёт вызов"
        else:
            idle = f"простой {_dur(h['idle_sec'])}"
            until = (f"уйдёт очереди в {_hm(h['release_at'])}" if h["release_reason"] == "очередь"
                     else f"снимется сама в {_hm(h['release_at'])}")
        out.append(f"Держит: «{h['name']}» — {h['why'] or '-'}; с {_hm(h['since'])}, вызовов {h['calls']}, "
                   f"последний {_hm(h['last'])}; {idle}; {until}.")
    else:
        out.append("Свободен.")
    if snap["queue"]:
        out.append(f"Ждут ({len(snap['queue'])}):")
        for i, w in enumerate(snap["queue"], 1):
            out.append(f"  №{i}: «{w['name']}» — {w['why'] or '-'} (ждёт с {_hm(w['since'] or now)}, "
                       f"{_dur(w['wait_sec'])})")
    else:
        out.append("Ждут: никого.")
    ho = snap.get("handed_off")
    if ho and now - ho.get("at", 0) < 3600 and ho.get("reason") == "cap":
        out.append(f"Последняя передача по пределу держания: «{ho['name']}» → «{ho.get('to', '-')}» в "
                   f"{_hm(ho['at'])} после {_dur(ho.get('held', 0))} подряд.")
    elif ho and now - ho.get("at", 0) < 3600:
        out.append(f"Последняя передача за простой: «{ho['name']}» → «{ho.get('to', '-')}» в {_hm(ho['at'])} "
                   f"после {_dur(ho.get('idle', 0))} без вызовов.")
    out.append(f"Правило: держатель без вызовов {_dur(HANDOFF_IDLE)} при ждущих отдаёт Chrome очереди "
               f"(таймер — {_dur(min(TIMER_GRACE, HANDOFF_IDLE))}); без ждущих аренда снимается через "
               f"{_dur(LEASE_IDLE)}; при ждущих любой держатель держит не дольше {_dur(HOLD_CAP)} подряд "
               f"(отдаёт после текущего вызова и встаёт в конец очереди).")
    return "\n".join(out)


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="lease.py")
    ap.add_argument("cmd", choices=["status", "acquire", "done", "release", "sweep"])
    ap.add_argument("--pid", type=int)
    ap.add_argument("--wait", type=float)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--why", default="снято вручную")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(snapshot(), ensure_ascii=False, indent=1) if a.json else status())
        return 0
    if a.cmd == "acquire":
        return acquire(a.pid, wait=a.wait)
    if a.cmd == "done":
        return done(a.pid)
    if a.cmd == "sweep":
        sweep()
        return 0
    ok = release(force=a.force, why=a.why)
    print("снята" if ok else "аренды у этой задачи нет")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
