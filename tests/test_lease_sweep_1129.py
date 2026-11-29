"""Аренда снимается по сроку простоя и тогда, когда до acquire() никто не доходит (инцидент bh-lease-idle-hold-1129).

29.11 аренду mmix-ad-comments (последний вызов 00:45) никто не снимал до 03:00: все вызовы отбивались кодом 75
на воротах «Разрешить» раньше acquire(), а срок проверял только acquire()/status(). Теперь lease.py sweep
(обёртка зовёт его первой строкой) снимает её и пишет в журнал, когда на самом деле вышел срок.
Герметично: свой HOME, свои процессы sleep, срок простоя 2 с вместо 10 мин. Chrome не нужен.

    python3 tests/test_lease_sweep_1129.py        # код 0 — всё прошло
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="bh-lease-sweep-"))
FAILS = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


ENV = {"PATH": "/usr/bin:/bin", "HOME": str(TMP), "BU_NAME": "default", "BH_LEASE_IDLE": "2"}


def lease_cli(*args, **extra):
    return subprocess.run(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *args],
                          env={**ENV, **extra}, capture_output=True, text=True)


def state():
    try:
        return json.loads((TMP / ".local/state/browser-harness/lease-default.json").read_text())
    except OSError:
        return {}


def log():
    try:
        return (TMP / ".local/state/browser-harness/lease.log").read_text()
    except OSError:
        return ""


sl = subprocess.Popen(["sleep", "60"])
try:
    r = lease_cli("acquire", "--pid", str(sl.pid), BU_AGENT="fake-holder")
    check("подставной держатель взял аренду", r.returncode == 0 and state().get("lease", {}).get("name") == "fake-holder")
    sl.kill(); sl.wait()
    lease_cli("done", "--pid", str(sl.pid), BU_AGENT="fake-holder")
    lease_cli("sweep")
    check("sweep до срока аренду не трогает", state().get("lease", {}).get("name") == "fake-holder")
    time.sleep(2.5)
    check("после срока, пока никто не спросил, запись ещё лежит (так было 29.11)", bool(state().get("lease")))
    r = lease_cli("sweep")
    check("sweep после срока снял аренду", r.returncode == 0 and state().get("lease") is None)
    check("в журнале снятие по простою", "RELEASE\tfake-holder" in log() and "простой" in log())

    # опоздавшая проверка: журнал называет время, когда срок вышел на самом деле
    st = state(); now = time.time()
    st["lease"] = {"id": "a:late", "name": "late-holder", "why": "-", "since": now - 3600, "last": now - 1800,
                   "active": [], "calls": 1, "kind": "timer", "boot": open("/proc/sys/kernel/random/boot_id").read().strip()}
    (TMP / ".local/state/browser-harness/lease-default.json").write_text(json.dumps(st))
    lease_cli("sweep")
    line = [l for l in log().splitlines() if "late-holder" in l]
    check("опоздавшее снятие пишет «срок вышел в …, снята при проверке в …»",
          bool(line) and "срок вышел в" in line[-1] and "снята при проверке в" in line[-1])

    # чужой Chrome (не default) sweep не трогает и аренды не заводит
    r = lease_cli("sweep", BU_NAME="threads-mmixbiz")
    check("sweep для чужого профиля — код 0, файлов аренды нет",
          r.returncode == 0 and not (TMP / ".local/state/browser-harness/lease-threads-mmixbiz.json").exists())
finally:
    if sl.poll() is None:
        sl.kill()

print("FAIL:", FAILS if FAILS else "нет")
sys.exit(1 if FAILS else 0)
