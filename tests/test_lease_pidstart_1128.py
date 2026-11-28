"""Очередь Chrome владельца: живость записи по отпечатку процесса (инцидент bh-lease-stale-waiter, 28.11.2026).

После перезагрузки 27.11 23:41 pid 25079 ожидающего mmix-ad-comments занял чужой поток node, os.kill считал
запись живой, все задачи получали 75. Теперь запись живая, только если совпали номер загрузки, время старта
процесса и cmdline. Герметично: свой HOME (состояние очереди во временной папке), свои процессы sleep,
гасятся по своим PID. Chrome не нужен.

    python3 tests/test_lease_pidstart_1128.py        # код 0 — всё прошло
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="bh-lease-test-"))
os.environ["HOME"] = str(TMP)                      # до импорта: STATE = $HOME/.local/state/browser-harness
for k in ("BU_CDP_WS", "BH_LEASE_WAIT", "TERM_HUB_NAME", "BU_AGENT"):
    os.environ.pop(k, None)
os.environ["BU_NAME"] = "default"
sys.path.insert(0, str(REPO))
import lease  # noqa: E402

assert str(lease.STATE).startswith(str(TMP)), lease.STATE
FAILS = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def qfile():
    return lease.STATE / "lease-default.json"


def write(st):
    lease.STATE.mkdir(parents=True, exist_ok=True)
    qfile().write_text(json.dumps(st, ensure_ascii=False))


sleeper = subprocess.Popen(["sleep", "120"])
try:
    pid = sleeper.pid
    for _ in range(100):                          # дождаться exec: до него cmdline ещё у python
        if "sleep" in ((lease._proc(pid) or (0, ""))[1]):
            break
        time.sleep(0.02)
    real = lease._stamp(pid)
    now = time.time()
    check("отпечаток живого процесса снят", real["pstart"] is not None and real["boot"] and "sleep" in real["pcmd"])
    check("свой отпечаток — живой", lease._alive(pid, real))
    check("pid жив, время старта другое — мёртвый", not lease._alive(pid, dict(real, pstart=real["pstart"] + 1)))
    check("pid жив, времени старта нет, cmdline другой — мёртвый",
          not lease._alive(pid, dict(real, pstart=None, pcmd="node /x/server.js")))
    check("время старта совпало, cmdline сменился после exec — тот же процесс, живой",
          lease._alive(pid, dict(real, pcmd="python3 wrapper.py")))
    check("pid жив, загрузка другая — мёртвый", not lease._alive(pid, dict(real, boot="0" * 8 + real["boot"][8:])))
    check("без отпечатка (старая запись) — как раньше по os.kill", lease._alive(pid))

    # сценарий инцидента: в очереди запись с живым pid, но процесс под этим номером уже другой
    stale = {"id": "u:mmix-ad-comments.service", "name": "mmix-ad-comments.service", "why": "тест", "pid": pid,
             "since": now, "seen": now, **dict(real, pstart=real["pstart"] + 1)}
    live = {"id": "u:alive.service", "name": "alive.service", "why": "тест", "pid": pid, "since": now, "seen": now, **real}
    write({"queue": [stale, live], "lease": None})
    st = json.loads(qfile().read_text())
    changed = lease._expire(st, time.time())
    check("_expire убирает запись с чужим процессом", changed and [w["id"] for w in st["queue"]] == ["u:alive.service"])

    # старая запись без номера загрузки, заведённая до загрузки машины, — мёртвая
    old = {"id": "u:old.service", "name": "old.service", "why": "тест", "pid": pid, "since": lease._boot_time() - 60}
    check("запись до текущей загрузки — мёртвая", not lease._waiter_alive(old))

    # acquire: мёртвая запись впереди больше не держит очередь — свободный Chrome берётся сразу, без 75
    write({"queue": [stale], "lease": None})
    env = dict(os.environ, BH_LEASE_HOLDER="тест-задача", CLAUDECODE="1")
    rc = lease.acquire(pid=pid, env=env, wait=0)
    st = json.loads(qfile().read_text())
    check("acquire берёт аренду мимо мёртвой записи (код 0)", rc == 0 and st["lease"]["id"] == "h:тест-задача")
    check("мёртвая запись убрана из очереди", not st["queue"])
    check("аренда помнит номер загрузки и отпечаток процесса",
          st["lease"]["boot"] == real["boot"] and st["lease"]["active_marks"][str(pid)]["pstart"] == real["pstart"])

    # аренда из прошлой загрузки снимается, даже если её pid сейчас занят живым процессом
    st["lease"]["boot"] = "prev-boot"
    write(st)
    st = json.loads(qfile().read_text())
    check("аренда прошлой загрузки снята", lease._expire(st, time.time()) and st["lease"] is None)

    # активный pid аренды с чужим временем старта не держит аренду живой
    write({"queue": [], "lease": {"id": "h:x", "name": "x", "why": "", "since": now, "last": now - 3600,
                                  "active": [pid], "calls": 1, "kind": "agent", "boot": real["boot"],
                                  "active_marks": {str(pid): dict(real, pstart=real["pstart"] + 1)}}})
    st = json.loads(qfile().read_text())
    lease._expire(st, time.time())
    check("активный pid с чужим стартом не держит аренду (простой снял её)", st["lease"] is None)

    # ожидающий в очереди, чей процесс жив и совпадает, остаётся на месте
    write({"queue": [live], "lease": {"id": "h:y", "name": "y", "why": "", "since": now, "last": now,
                                      "active": [], "calls": 1, "kind": "agent", "boot": real["boot"]}})
    st = json.loads(qfile().read_text())
    lease._expire(st, time.time())
    check("живой ожидающий остаётся в очереди", [w["id"] for w in st["queue"]] == ["u:alive.service"])
finally:
    sleeper.terminate()
    sleeper.wait(5)
    import shutil
    shutil.rmtree(TMP, ignore_errors=True)

print("ВСЁ ПРОШЛО" if not FAILS else f"ПРОВАЛ: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
