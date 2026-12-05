"""Таймер, отпущенный по пределу держания, ждёт возврата дольше обычного (05.12).

Обычно таймер ждёт в очереди min(10 мин, BU_LOCK_WAIT). После уступки по пределу новый держатель тоже может держать
до предела плюс вызов, и таймер получил бы 75 и потерял шаг. Теперь отпущенный по пределу таймер ждёт до
min(BU_LOCK_WAIT, предел + 2 мин). В тесте обычное ожидание таймера сжато до 5 с (BH_LEASE_UNIT_WAIT), предел 20 с,
BU_LOCK_WAIT 60 с: B держит 12 с, A обязан дождаться, а не выйти с 75 через 5 с.

    python3 tests/test_lease_cap_requeue_1205.py      # код 0 — всё прошло
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(os.environ.get("BH_DIR") or Path(__file__).resolve().parent.parent)
TMP = Path(tempfile.mkdtemp(prefix="bh-lease-requeue-"))
BASE = {"PATH": "/usr/bin:/bin", "HOME": str(TMP), "BU_NAME": "default", "BU_AGENT": "lease-test",
        "BH_LEASE_HOLD_CAP": "20", "BH_LEASE_UNIT_WAIT": "5", "BU_LOCK_WAIT": "60"}
FAILS = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)
    if not cond:
        FAILS.append(name)


def env(h, wait=None):
    e = {**BASE, "BH_LEASE_HOLDER": h, "BH_OWNER_WHY": f"тест {h}"}
    if wait is not None:
        e["BH_LEASE_WAIT"] = str(wait)
    return e


def cli(*a, h, wait=None):
    return subprocess.run(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *a], env=env(h, wait), capture_output=True, text=True)


def holder():
    try:
        return (json.loads((TMP / ".local/state/browser-harness/lease-default.json").read_text()).get("lease") or {}).get("name")
    except (OSError, ValueError):
        return None


def step(dur=0.3):
    call = subprocess.Popen(["sleep", str(dur)])
    r = cli("acquire", "--pid", str(call.pid), h="A")
    call.wait()
    if r.returncode == 0:
        cli("done", "--pid", str(call.pid), h="A")
    return r


check("A взял Chrome", step().returncode == 0 and holder() == "A")
b = subprocess.Popen(["/usr/bin/python3", "-I", str(REPO / "lease.py"), "acquire", "--pid", "0"], env=env("B", wait=60),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
t0 = time.time()
while holder() == "A" and time.time() - t0 < 60:
    step()
    time.sleep(0.5)
check("B получил Chrome по пределу", b.wait(timeout=10) == 0 and holder() == "B")
t_a = time.time()
a = subprocess.Popen(["/usr/bin/python3", "-I", str(REPO / "lease.py"), "acquire", "--pid", "0"], env=env("A"),
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
time.sleep(10)
check("A через 10 с всё ещё ждёт (обычное ожидание 5 с продлено)", a.poll() is None, f"код {a.poll()}")
cli("release", h="B")
rc = a.wait(timeout=10) if a.poll() is None else a.returncode
check("после B Chrome снова у A, без 75", rc == 0 and holder() == "A", f"код {rc}, ждал {time.time() - t_a:.1f} с")
# обычный таймер без отпуска по пределу ждёт как раньше: 5 с и 75
cli("release", h="A")
cli("acquire", "--pid", "0", h="B", wait=0)
t = time.time()
r = cli("acquire", "--pid", "0", h="C")
check("таймер без отпуска по пределу ждёт обычные 5 с и получает 75", r.returncode == 75 and 4 <= time.time() - t <= 12,
      f"код {r.returncode}, {time.time() - t:.1f} с")
print("FAIL:", FAILS) if FAILS else print("ВСЁ ПРОШЛО")
sys.exit(1 if FAILS else 0)
