"""Ввод харнесса не сбрасывает простой владельца (инцидент bh-agent-input-resets-idle, 09.12).

09.12 22:26 и 22:46 агенты ICO-оплаты и TikTok Ads входили в Chrome владельца при простое 10 мин; их XTest
(fill_saved_password → xkeys.py, курсор human.py → xmouse.py) сбрасывал простой X, и через 2–5 с
nightgate.owner_present() закрывал Chrome кодом 75 им самим и всей очереди.

Два слоя:
  * логика окна своего ввода (owninput.py) на подменённых часах и простое X;
  * живой X: свой Xvfb, настоящий xmouse.py харнесса двигает курсор — простой владельца растёт;
    «рука владельца» (XTest мимо харнесса) — простой падает в 0, owner_present() и decide() закрывают Chrome.
На коде до правки живой слой падает: движение xmouse.py сбрасывает простой, owner_present() непустой.

    python3 -m pytest -q tests/test_own_input_idle_1209.py
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(os.environ.get("BH_DIR") or Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(REPO))
import nightgate as n  # noqa: E402
import owninput as oi  # noqa: E402

SYS_PY = "/usr/bin/python3"   # xmouse.py запускается им (в venv харнесса нет Xlib)


@pytest.fixture(autouse=True)
def own_file(tmp_path, monkeypatch):
    f = tmp_path / "own-input.json"
    monkeypatch.setattr(oi, "OWN_INPUT", f)
    monkeypatch.setenv("BH_OWN_INPUT_FILE", str(f))
    monkeypatch.setattr(n, "in_meeting", lambda: "")
    monkeypatch.setattr(n, "desk_hold", lambda: "")
    return f


class FakeX:
    """Часы и простой X: last — время последнего события X (любого: нашего и владельца)."""

    def __init__(self, now=1_000_000.0, owner_ago=700.0):
        self.now, self.last = now, now - owner_ago

    def clock(self):
        return self.now

    def idle(self):
        return int((self.now - self.last) * 1000)

    def event(self):          # событие X в текущий момент
        self.last = self.now

    def wait(self, s):
        self.now += s


def harness_burst(x, m, events=20, step=0.02):
    """Харнесс шлёт серию XTest: tick() перед каждым событием, событие сбрасывает простой X."""
    for _ in range(events):
        m.tick()
        x.event()
        x.wait(step)
    m.flush()


def owner_idle(x):
    return oi.owner_idle_ms(x.idle(), now=x.now)


# ---------------- логика окна ----------------
def test_harness_input_keeps_owner_idle():
    x = FakeX(owner_ago=700)
    m = oi.Marker(idle_fn=x.idle, clock=x.clock)
    harness_burst(x, m)
    x.wait(3)
    assert x.idle() < 5000                         # простой X наш ввод сбросил
    assert owner_idle(x) >= 700_000                # а простой владельца идёт дальше


def test_owner_input_after_harness_resets():
    x = FakeX(owner_ago=700)
    m = oi.Marker(idle_fn=x.idle, clock=x.clock)
    harness_burst(x, m)
    x.wait(5)
    x.event()                                      # владелец тронул мышь через 5 с после нас
    x.wait(1)
    assert owner_idle(x) < 2000


def test_owner_input_in_pause_between_harness_bursts():
    """Владелец тронул клавиатуру в паузе скрипта, потом харнесс снова двигает курсор — его ввод не теряется."""
    x = FakeX(owner_ago=700)
    m = oi.Marker(idle_fn=x.idle, clock=x.clock)
    harness_burst(x, m)
    x.wait(10)
    x.event()                                      # его клавиша
    owner_t = x.now
    x.wait(10)
    harness_burst(x, m)
    x.wait(1)
    assert owner_idle(x) == pytest.approx((x.now - owner_t) * 1000, abs=50)


def test_window_carries_over_to_next_script():
    """Два скрипта подряд (два процесса xmouse/xkeys): между ними X трогали только мы — простой владельца не теряется."""
    x = FakeX(owner_ago=650)
    harness_burst(x, oi.Marker(idle_fn=x.idle, clock=x.clock))
    x.wait(30)
    harness_burst(x, oi.Marker(idle_fn=x.idle, clock=x.clock))
    x.wait(2)
    assert owner_idle(x) >= 680_000


def test_cursor_taken_by_owner():
    """xmouse.py увидел, что курсор ушёл не туда (рука владельца) — это его ввод."""
    x = FakeX(owner_ago=700)
    m = oi.Marker(idle_fn=x.idle, clock=x.clock)
    harness_burst(x, m)
    x.event()
    m.owner()
    x.wait(0.5)
    assert owner_idle(x) < 1000


def test_forged_window_not_trusted(own_file):
    """Окно в будущем или длиннее часа ворота не принимают — подделкой файла владельца не спрятать."""
    import json
    x = FakeX(owner_ago=0)
    own_file.write_text(json.dumps({"owner_last": x.now - 9000, "start": x.now - 10, "end": x.now + 3600}))
    assert owner_idle(x) < 1000
    own_file.write_text(json.dumps({"owner_last": x.now - 9000, "start": x.now - 7200, "end": x.now}))
    assert owner_idle(x) < 1000


def test_no_marker_counts_everything():
    x = FakeX(owner_ago=3)
    assert owner_idle(x) == 3000


def test_gate_uses_owner_idle(monkeypatch):
    """nightgate.owner_present() и decide(): наш ввод не закрывает Chrome, ввод владельца закрывает кодом 75."""
    x = FakeX(owner_ago=700)
    monkeypatch.setattr(n, "x_idle_ms", x.idle)
    monkeypatch.setattr(oi.time, "time", x.clock)
    monkeypatch.setattr(n, "PRESENT_S", 600)
    env = {"BU_NAME": "default", "BU_AGENT": "ico-pay", "BH_OWNER_WHY": "его кабинет ICO: оплата"}
    m = oi.Marker(idle_fn=x.idle, clock=x.clock)
    harness_burst(x, m)
    x.wait(2)
    assert n.owner_present() == ""
    ok, why = n.decide(env=env, tty=False, unit="osmozg-agent-x.service")
    assert "владелец за компьютером" not in why
    x.wait(5)
    x.event()                                      # владелец взял мышь
    x.wait(1)
    assert n.owner_present().startswith("трогал мышь/клавиатуру")
    ok, why = n.decide(env=env, tty=False, unit="osmozg-agent-x.service")
    assert ok is False and "владелец за компьютером" in why


# ---------------- живой X: Xvfb + настоящий xmouse.py ----------------
def _xvfb_ok():
    if not shutil.which("Xvfb") or not Path(SYS_PY).exists():
        return False
    return subprocess.run([SYS_PY, "-c", "import Xlib.ext.xtest"], capture_output=True).returncode == 0


@pytest.fixture
def xvfb(monkeypatch):
    if not _xvfb_ok():
        pytest.skip("нет Xvfb или python3-xlib")
    for num in range(97, 120):
        if not Path(f"/tmp/.X11-unix/X{num}").exists() and not Path(f"/tmp/.X{num}-lock").exists():
            break
    disp = f":{num}"
    # -noreset: без него Xvfb перезапускается, когда уходит последний клиент, и простой X обнуляется сам
    p = subprocess.Popen(["Xvfb", disp, "-screen", "0", "800x600x24", "-nolisten", "tcp", "-noreset"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        if Path(f"/tmp/.X11-unix/X{num}").exists():
            break
        time.sleep(0.1)
    monkeypatch.setenv("BU_XDISPLAY", disp)
    monkeypatch.delenv("XAUTHORITY", raising=False)
    yield disp
    p.terminate()
    p.wait(5)


def owner_hand(disp):
    """Рука владельца: событие X мимо харнесса (без метки)."""
    code = ("import sys;from Xlib import X,display;from Xlib.ext import xtest;d=display.Display(sys.argv[1]);"
            "xtest.fake_input(d,X.MotionNotify,x=400,y=300);d.sync()")
    subprocess.run([SYS_PY, "-I", "-c", code, disp], check=True, timeout=10)


def test_live_xvfb_harness_cursor_vs_owner(xvfb, monkeypatch):
    monkeypatch.setattr(n, "PRESENT_S", 2)
    owner_hand(xvfb)                               # владелец последний раз трогал мышь
    time.sleep(2.5)
    assert oi.x_idle_ms() >= 2000 and n.owner_present() == ""
    # агент: настоящий xmouse.py харнесса ведёт курсор (как human.py с BH_HUMAN_CURSOR=auto)
    xm = subprocess.Popen([SYS_PY, "-I", str(REPO / "xmouse.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, bufsize=1, env={**os.environ})
    assert xm.stdout.readline().strip() == "ready"
    for i in range(30):
        xm.stdin.write(f"{100 + i * 5} {100 + i * 3}\n")
        xm.stdin.flush()
        time.sleep(0.02)
    xm.stdin.write("pos\n"); xm.stdin.flush()
    assert xm.stdout.readline().split() == ["245", "187"]       # курсор X правда ушёл
    xm.stdin.write("idle\n"); xm.stdin.flush()
    seen_by_xmouse = int(xm.stdout.readline())
    xm.stdin.write("q\n"); xm.stdin.flush(); xm.wait(5)
    time.sleep(0.3)
    raw, own = oi.x_idle_ms(), n.idle_ms()
    assert raw < 1500, raw                         # XTest харнесса простой X сбросил
    assert own >= 2500, (raw, own)                 # простой владельца продолжает расти
    assert seen_by_xmouse >= 2500                  # human.py тоже видит его простой, а не свой ввод
    assert n.owner_present() == "", n.owner_present()
    time.sleep(1)
    assert n.idle_ms() >= own + 900                # и растёт дальше
    # владелец тронул мышь — Chrome закрыт
    time.sleep(1.5)                                # вне окна нашего ввода
    owner_hand(xvfb)
    assert n.idle_ms() < 1000
    assert n.owner_present().startswith("трогал мышь/клавиатуру")
    ok, why = n.decide(env={"BU_NAME": "default", "BU_AGENT": "tiktok-ads"}, tty=False,
                       unit="osmozg-agent-x.service")
    assert ok is False and "владелец за компьютером" in why
