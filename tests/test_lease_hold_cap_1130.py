"""Предел держания таймера: при ждущих таймер держит Chrome не дольше BH_LEASE_HOLD_CAP подряд (30.11).

29–30.11 ночной запрос индексации gsc-request-indexing держал Chrome владельца 23:54–00:39 (58 вызовов, паузы
между шагами меньше 150 с, так что уступка за простой не срабатывала); gsc-validate-night-1129 дважды упал с 75,
сборщик Messenger пропускал проходы. Теперь таймер, который держит дольше предела (15 мин), а в очереди ждут,
отдаёт аренду после текущего шага; его следующий вызов встаёт в конец очереди.

Настоящие процессы: таймер A делает шаги (вызов = живой процесс sleep, потом done) каждые ~1 с, B и C отдельными
процессами ждут в очереди (lease.py acquire). Chrome не нужен и не трогается: lease.py работает только со своим
файлом состояния, свой HOME во временной папке.

    python3 tests/test_lease_hold_cap_1130.py                        # предел 6 с
    BH_TEST_CAP=900 python3 tests/test_lease_hold_cap_1130.py         # боевой предел 15 мин (~16 мин)
Код 0 — всё прошло.
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(os.environ.get("BH_DIR") or Path(__file__).resolve().parent.parent)
TMP = Path(tempfile.mkdtemp(prefix="bh-lease-holdcap-"))
CAP = float(os.environ.get("BH_TEST_CAP", "6"))
FAILS = []
# таймер: без CLAUDECODE и прочих признаков агента; простой при ждущих — большой, чтобы срабатывал только предел
ENV = {"PATH": "/usr/bin:/bin", "HOME": str(TMP), "BU_NAME": "default", "BH_LEASE_HOLD_CAP": str(int(CAP)),
       "BH_LEASE_HANDOFF_IDLE": "120", "BH_LEASE_IDLE": "600"}


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)
    if not cond:
        FAILS.append(name)


def _env(holder, wait=None):
    env = {**ENV, "BH_LEASE_HOLDER": holder, "BH_OWNER_WHY": f"тест {holder}"}
    if wait is not None:
        env["BH_LEASE_WAIT"] = str(wait)
    return env


def cli(*args, holder, wait=None):
    return subprocess.run(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *args], env=_env(holder, wait),
                          capture_output=True, text=True)


def popen(*args, holder, wait):
    return subprocess.Popen(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *args], env=_env(holder, wait),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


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


def holder_name():
    return (state().get("lease") or {}).get("name")


def step(holder="A", dur=0.5, wait=0):
    """Один шаг таймера: acquire с живым PID вызова, вызов идёт dur с, done. Код acquire."""
    call = subprocess.Popen(["sleep", str(dur)])
    r = cli("acquire", "--pid", str(call.pid), holder=holder, wait=wait)
    call.wait()
    if r.returncode == 0:
        cli("done", "--pid", str(call.pid), holder=holder)
    return r


print(f"предел держания {CAP:.0f} с, папка {TMP}")

# 1. Без ждущих таймер держит дольше предела: шаги идут, аренда его
t0 = time.time()
check("таймер A взял Chrome", step().returncode == 0 and holder_name() == "A")
while time.time() - t0 < CAP + 1.5:
    rc = step().returncode
    if rc != 0:
        break
    time.sleep(0.3)
check("без ждущих A держит дольше предела", rc == 0 and holder_name() == "A" and state()["lease"].get("kind") == "timer")

# 2. Предел вышел, но идёт шаг A — шаг не прерываем: ждущий B не берёт, пока вызов A жив
long_call = subprocess.Popen(["sleep", "4"])
check("A начал длинный шаг", cli("acquire", "--pid", str(long_call.pid), holder="A", wait=0).returncode == 0)
b = popen("acquire", "--pid", "0", holder="B", wait=CAP + 60)
time.sleep(1.0)
c = popen("acquire", "--pid", "0", holder="C", wait=CAP + 60)
time.sleep(1.5)
check("во время шага A аренда у A, B и C в очереди",
      holder_name() == "A" and [w["name"] for w in state()["queue"]] == ["B", "C"],
      f"держит {holder_name()}, очередь {[w['name'] for w in state().get('queue', [])]}")
long_call.wait()
cli("done", "--pid", str(long_call.pid), holder="A")
t_done = time.time()

# 3. Шаг кончился — B получает аренду сразу (до порога простоя 120 с), в журнале отпуск по пределу
rc_b = b.wait(timeout=30)
took = time.time() - t_done
check("B получил Chrome после шага A по пределу", rc_b == 0 and holder_name() == "B" and took < 10, f"через {took:.1f} с")
check("в журнале RELEASE «предел держания» с именем следующего",
      any("RELEASE" in ln and "предел держания" in ln and "следующий B" in ln for ln in log().splitlines()))
ho = state().get("handed_off") or {}
check("передача помечена как предел", ho.get("reason") == "cap" and ho.get("name") == "A" and ho.get("to") == "B")

# 4. Следующий вызов A встаёт в конец очереди — за C
a2 = popen("acquire", "--pid", "0", holder="A", wait=60)
time.sleep(1.5)
q = [w["name"] for w in state()["queue"]]
check("A встал в конец очереди за C", q == ["C", "A"], f"очередь {q}")

# 5. B закончил — Chrome у C, а A ждёт дальше
cli("release", holder="B")
rc_c = c.wait(timeout=15)
check("после B Chrome у C, не у A", rc_c == 0 and holder_name() == "C")
cli("release", holder="C")
rc_a = a2.wait(timeout=15)
check("после C Chrome снова у A, предел считается заново", rc_a == 0 and holder_name() == "A"
      and time.time() - state()["lease"]["since"] < 10)

# 6. A без ожидания (wait 0) после отпуска по пределу видит понятную причину в коде 75
cli("release", holder="A")
step(holder="A")                                       # взял снова
d = popen("acquire", "--pid", "0", holder="D", wait=CAP + 30)
deadline = time.time() + CAP + 20
while time.time() < deadline and holder_name() == "A":
    step(dur=0.2)
    time.sleep(0.2)
r = cli("acquire", "--pid", "0", holder="A", wait=0)
check("A снова отпущен по пределу; его вызов — 75 с причиной «предел»",
      r.returncode == 75 and "предел" in r.stderr and d.wait(timeout=10) == 0, r.stderr.strip()[:200])

for p in (b, c, a2, d):
    if p.poll() is None:
        p.kill()
print("\n".join(ln for ln in log().splitlines() if "RELEASE" in ln))
print("FAIL:", FAILS) if FAILS else print("ВСЁ ПРОШЛО")
sys.exit(1 if FAILS else 0)
