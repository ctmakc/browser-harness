"""Предел держания для любого держателя: держатель шлёт вызов каждые 30 с 15 мин, в очереди ждёт второй (05.12).

05.12 00:01–00:29 gsc-request-indexing держал аренду Chrome владельца больше 25 мин (вызов за вызовом по ящикам
ctmakc/devonesoft1/tvarius02), агенты и omni-tiktok стояли в очереди; 04.12 23:24–23:37 то же делал
mmix-ad-comments (инцидент bh-lease-blind-timer-starve-1204). Правило «150 с без вызова» таких не отпускает.
Теперь любой держатель, который держит дольше BH_LEASE_HOLD_CAP (10 мин) подряд при ждущих, отдаёт аренду после
текущего вызова и встаёт в конец очереди; дождавшись, продолжает свои вызовы.

Сценарий (настоящие процессы, Chrome не нужен, свой HOME во временной папке):
  * держатель A каждые PERIOD с делает вызов (живой процесс sleep CALL с, acquire --pid, done) в течение TOTAL с;
  * через PERIOD после начала второй B встаёт в очередь (lease.py acquire) и ждёт;
  * B должен получить аренду не позже чем через предел + один вызов (PERIOD) от начала держания A;
  * B держит два вызова и отпускает; A встаёт в очередь заново и доделывает все свои вызовы.
Проверяется для A-таймера и A-агента.

    python3 tests/test_lease_hold_cap_1205.py                      # ускорено в 10 раз: 3 с × 90 с, предел 60 с (~3,5 мин)
    BH_TEST_SCALE=1 python3 tests/test_lease_hold_cap_1205.py      # боевое: 30 с × 15 мин, предел 10 мин (~16 мин, только таймер)
Код 0 — всё прошло.
"""
import json, os, subprocess, sys, tempfile, threading, time
from pathlib import Path

REPO = Path(os.environ.get("BH_DIR") or Path(__file__).resolve().parent.parent)
SCALE = float(os.environ.get("BH_TEST_SCALE", "0.1"))
PERIOD, TOTAL, CAP, CALL = 30 * SCALE, 900 * SCALE, 600 * SCALE, max(0.3, 3 * SCALE)
FAILS = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)
    if not cond:
        FAILS.append(name)


def run(kind):
    tmp = Path(tempfile.mkdtemp(prefix=f"bh-lease-cap1205-{kind}-"))
    st_dir = tmp / ".local/state/browser-harness"
    base = {"PATH": "/usr/bin:/bin", "HOME": str(tmp), "BU_NAME": "default", "BH_LEASE_HOLD_CAP": str(int(CAP)),
            "BH_LEASE_IDLE": "600", "BU_AGENT": "lease-test"}  # уступка за простой — по умолчанию (агент 180 с, таймер 150 с)

    def env(holder, wait=None, agent=False):
        e = {**base, "BH_LEASE_HOLDER": holder, "BH_OWNER_WHY": f"тест {holder}"}
        if agent:
            e["CLAUDE_CODE_SESSION_ID"] = f"test-{holder}-session"
        if wait is not None:
            e["BH_LEASE_WAIT"] = str(wait)
        return e

    def cli(*args, holder, wait=None, agent=False):
        return subprocess.run(["/usr/bin/python3", "-I", str(REPO / "lease.py"), *args],
                              env=env(holder, wait, agent), capture_output=True, text=True)

    def state():
        try:
            return json.loads((st_dir / "lease-default.json").read_text())
        except (OSError, ValueError):
            return {}

    def log():
        try:
            return (st_dir / "lease.log").read_text()
        except OSError:
            return ""

    print(f"\n== держатель A — {kind}: вызов каждые {PERIOD:.0f} с, {CALL:.1f} с на вызов, {TOTAL:.0f} с, "
          f"предел {CAP:.0f} с; папка {tmp}", flush=True)
    a_agent = kind == "agent"
    a_res = {"ok": 0, "busy": 0, "planned": 0, "waited_max": 0.0}

    def holder_a():
        t0 = time.time()
        k = 0
        while True:
            due = t0 + k * PERIOD
            if due - t0 >= TOTAL:
                break
            time.sleep(max(0.0, due - time.time()))
            a_res["planned"] += 1
            call = subprocess.Popen(["sleep", str(CALL)])
            t_req = time.time()
            # после отпуска по пределу A ждёт в очереди: таймер до 10 мин, агент — сколько скажет BH_LEASE_WAIT
            r = cli("acquire", "--pid", str(call.pid), holder="A", wait=TOTAL, agent=a_agent)
            a_res["waited_max"] = max(a_res["waited_max"], time.time() - t_req)
            call.wait()
            if r.returncode == 0:
                cli("done", "--pid", str(call.pid), holder="A", agent=a_agent)
                a_res["ok"] += 1
            else:
                a_res["busy"] += 1
                print("A получил", r.returncode, r.stderr.strip()[:200], flush=True)
            k += 1
            # вызов A шёл дольше периода (ждал в очереди) — следующий вызов сразу, как в живом таймере
            if time.time() > t0 + k * PERIOD:
                t0 = time.time() - k * PERIOD

    th = threading.Thread(target=holder_a, daemon=True)
    th.start()
    time.sleep(1.0)
    lease = state().get("lease") or {}
    a_since = lease.get("since", time.time())
    check(f"[{kind}] A взял Chrome", lease.get("name") == "A" and lease.get("kind") == kind, f"{lease.get('kind')}")

    time.sleep(max(0.0, a_since + PERIOD - time.time()))
    b = subprocess.Popen(["/usr/bin/python3", "-I", str(REPO / "lease.py"), "acquire", "--pid", "0"],
                         env=env("B", wait=TOTAL + 60), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    b_start = time.time()
    time.sleep(2.5)
    q = [w["name"] for w in state().get("queue", [])]
    check(f"[{kind}] B ждёт в очереди, Chrome у A", q == ["B"] and (state().get("lease") or {}).get("name") == "A", f"очередь {q}")

    # пока B ждёт, A держит, но не дольше предела + один вызов
    max_hold = 0.0
    while b.poll() is None and time.time() - a_since < CAP + 3 * PERIOD + 30:
        ls = state().get("lease") or {}
        if ls.get("name") == "A":
            max_hold = max(max_hold, time.time() - ls.get("since", time.time()))
        time.sleep(0.2)
    try:
        rc_b = b.wait(timeout=5)
    except subprocess.TimeoutExpired:            # старый код: B всё ещё ждёт за A
        rc_b = None
    b_took = time.time()
    ls = state().get("lease") or {}
    took_rel = b_took - a_since
    check(f"[{kind}] B получил Chrome", rc_b == 0 and ls.get("name") == "B", f"код {rc_b}, держит {ls.get('name')}")
    check(f"[{kind}] B получил не позже предела + один вызов", took_rel <= CAP + PERIOD,
          f"через {took_rel:.1f} с от начала держания A, предел {CAP:.0f} + вызов {PERIOD:.0f} = {CAP + PERIOD:.0f} с; "
          f"B ждал {b_took - b_start:.1f} с")
    check(f"[{kind}] A при ждущем не держал дольше предела + одного вызова", max_hold <= CAP + PERIOD,
          f"дольше всего {max_hold:.1f} с")
    check(f"[{kind}] A не отпущен раньше предела", took_rel >= CAP, f"{took_rel:.1f} с")
    rel = [ln for ln in log().splitlines() if "RELEASE" in ln and "предел держания" in ln]
    check(f"[{kind}] в журнале RELEASE «предел держания … следующий B»", any("следующий B" in ln for ln in rel),
          rel[-1][:200] if rel else "нет строки")
    ho = state().get("handed_off") or {}
    check(f"[{kind}] передача помечена как предел", ho.get("reason") == "cap" and ho.get("name") == "A" and ho.get("to") == "B")

    # B держит два вызова A-периода и отпускает (finish_task); A, вставший в очередь, продолжает
    time.sleep(max(0.0, 2 * PERIOD - 1))
    q = [w["name"] for w in state().get("queue", [])]
    check(f"[{kind}] A встал в очередь за B", q == ["A"], f"очередь {q}")
    cli("release", holder="B")
    t_rel = time.time()
    while time.time() - t_rel < 10 and (state().get("lease") or {}).get("name") != "A":
        time.sleep(0.2)
    check(f"[{kind}] после B Chrome снова у A", (state().get("lease") or {}).get("name") == "A",
          f"через {time.time() - t_rel:.1f} с")

    th.join(timeout=TOTAL + 120)
    check(f"[{kind}] A доделал все вызовы, ни одного 75", a_res["busy"] == 0 and a_res["ok"] == a_res["planned"],
          f"{a_res['ok']} из {a_res['planned']}, 75: {a_res['busy']}, дольше всего ждал {a_res['waited_max']:.1f} с")
    if b.poll() is None:
        b.kill()
    print("\n".join(ln for ln in log().splitlines() if ln.split("\t")[1] in ("TAKE", "RELEASE", "WAIT")), flush=True)


kinds = os.environ.get("BH_TEST_KINDS") or ("timer,agent" if SCALE < 1 else "timer")
for kind in kinds.split(","):
    run(kind)
print("FAIL:", FAILS) if FAILS else print("ВСЁ ПРОШЛО")
sys.exit(1 if FAILS else 0)
