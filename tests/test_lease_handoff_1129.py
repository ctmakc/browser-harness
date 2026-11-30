"""Держатель без вызовов при ждущем в очереди отдаёт Chrome сам (29.11, урок владельца «нахуя ждать 20 мин??!!»).

29.11 21:54–22:03 агент upmove-dns-resend-1129 держал Chrome владельца, пока ждал владельца, вызовов не делал;
агент книг ebooks-dropbox-upload-1129 стоял в очереди 9 мин. Теперь: держатель молчит HANDOFF_IDLE
(3 мин, BH_LEASE_HANDOFF_IDLE), в очереди кто-то ждёт — аренда уходит первому в очереди без ручных действий.

Два настоящих процесса: A берёт аренду одним «вызовом» и молчит, B отдельным процессом встаёт в очередь
(lease.py acquire ждёт) и должен получить Chrome через порог простоя. Chrome не нужен и не трогается:
lease.py работает только со своим файлом состояния. Свой HOME во временной папке.

    python3 tests/test_lease_handoff_1129.py                         # порог 4 с
    BH_TEST_HANDOFF=180 python3 tests/test_lease_handoff_1129.py      # боевой порог 3 мин (идёт ~7 мин)
Код 0 — всё прошло.
"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path

REPO = Path(os.environ.get("BH_DIR") or Path(__file__).resolve().parent.parent)
TMP = Path(tempfile.mkdtemp(prefix="bh-lease-handoff-"))
T = float(os.environ.get("BH_TEST_HANDOFF", "4"))
FAILS = []
ENV = {"PATH": "/usr/bin:/bin", "HOME": str(TMP), "BU_NAME": "default",
       "BH_LEASE_HANDOFF_IDLE": str(int(T)), "BH_LEASE_IDLE": "600", "CLAUDECODE": "1"}


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)
    if not cond:
        FAILS.append(name)


def cli(*args, holder, wait=None, **kw):
    env = {**ENV, "BH_LEASE_HOLDER": holder, "BH_OWNER_WHY": f"тест {holder}"}
    if wait is not None:
        env["BH_LEASE_WAIT"] = str(wait)
    return subprocess.run(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *args], env=env,
                          capture_output=True, text=True, **kw)


def popen(*args, holder, wait):
    env = {**ENV, "BH_LEASE_HOLDER": holder, "BH_OWNER_WHY": f"тест {holder}", "BH_LEASE_WAIT": str(wait)}
    return subprocess.Popen(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *args], env=env,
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


def stamp():
    return time.strftime("%H:%M:%S")


print(f"порог простоя {T:.0f} с, папка {TMP}")

# 1. A — первый процесс: один вызов (живой процесс sleep вместо вызова браузера), потом молчит
call_a = subprocess.Popen(["sleep", "600"])
r = cli("acquire", "--pid", str(call_a.pid), holder="A")
check("A взял Chrome", r.returncode == 0 and holder_name() == "A")

# 2. Пока вызов A идёт, ждущий B Chrome не отбирает, даже когда порог прошёл
b = popen("acquire", "--pid", "0", holder="B", wait=T + 3)
time.sleep(T + 4.5)
check("идёт вызов A — B не отобрал, ушёл с кодом 75", b.wait(timeout=10) == 75 and holder_name() == "A")
call_a.kill(); call_a.wait()
cli("done", "--pid", str(call_a.pid), holder="A")
a_last = time.time()
print(f"{stamp()} вызов A закончился, A молчит")

# 3. Без ждущих A держит и после порога (снимется только по 10 мин простоя)
time.sleep(T + 1)
r = cli("sweep", holder="X")
check("никто не ждёт — A держит и после порога", holder_name() == "A")

# 4. A делает новый вызов — простой с нуля; B встаёт в очередь отдельным процессом
r = cli("acquire", "--pid", "0", holder="A")
a_last = time.time()
b_wait_proc = subprocess.Popen(["sleep", "600"])         # «вызов» B, чей PID держит его место в очереди
b = popen("acquire", "--pid", str(b_wait_proc.pid), holder="B", wait=T * 3 + 30)
b_start = time.time()
print(f"{stamp()} B встал в очередь (процесс {b.pid}), A молчит")
time.sleep(min(2.5, T / 2))
st = cli("status", holder="X").stdout
print("---- lease status, пока B ждёт ----\n" + st + "\n----")
check("статус называет держателя A", "Держит: «A»" in st)
check("статус показывает простой держателя", "простой" in st)
check("статус показывает B в очереди", "№1: «B»" in st)
check("статус говорит, когда Chrome уйдёт очереди", "уйдёт очереди в" in st)
js = json.loads(cli("status", "--json", holder="X").stdout)
check("status --json: держатель, простой, очередь",
      js["holder"]["name"] == "A" and js["holder"]["idle_sec"] >= 1 and js["queue"][0]["name"] == "B"
      and js["holder"]["release_reason"] == "очередь")

# 5. B получает Chrome сам, без ручных действий, через порог после последнего вызова A
rc = b.wait(timeout=T * 3 + 40)
got = time.time()
print(f"{stamp()} B вышел из ожидания с кодом {rc}: через {got - a_last:.1f} с после последнего вызова A, "
      f"ждал {got - b_start:.1f} с")
check("B получил Chrome (код 0)", rc == 0 and holder_name() == "B")
check(f"передача через порог {T:.0f} с, не раньше и без задержки", T <= got - a_last <= T + 4,
      f"{got - a_last:.1f} с")
check("в журнале передача за простой", "держатель уступил очереди" in log() and "следующий B" in log())
st = cli("status", holder="X").stdout
print("---- lease status после передачи ----\n" + st + "\n----")
check("статус: держит B, передача A → B записана", "Держит: «B»" in st and "«A» → «B»" in st)

# 6. A проснулся: Chrome уже у B, A узнаёт, что аренда ушла за простой, и встаёт в очередь
r = cli("acquire", "--pid", "0", holder="A", wait=0)
print("---- A после передачи ----\n" + r.stderr.strip() + "\n----")
check("A получает 75 и объяснение «ушла очереди»", r.returncode == 75 and "ушла очереди" in r.stderr
      and "вкладка ваша осталась открытой" in r.stderr)

# 7. уборка: B отдаёт Chrome
b_wait_proc.kill(); b_wait_proc.wait()
cli("release", holder="B")

# 8. Через обёртку: browser-harness lease status работает без ворот и без Chrome
wr = subprocess.run(["bash", str(REPO / "owner-wrapper.sh"), "lease", "status"],
                    env={**ENV, "BROWSER_HARNESS_HOME": str(TMP), "BH_DIR": str(REPO)},
                    capture_output=True, text=True)
print("---- browser-harness lease status ----\n" + wr.stdout.strip() + "\n----")
check("browser-harness lease status отвечает", wr.returncode == 0 and "Правило:" in wr.stdout)

print(f"\nжурнал {TMP}/.local/state/browser-harness/lease.log:\n" + log())
print("ИТОГ: " + ("всё прошло" if not FAILS else f"провалено {len(FAILS)}: {FAILS}"))
sys.exit(1 if FAILS else 0)
