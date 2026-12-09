"""Признак встречи в nightgate.owner_present() (09.12).

09.12 14:54 агент взял Chrome владельца посреди видеовстречи: мышь он не трогал, простой > 10 мин.
Теперь камера включена (UVC-поток в bAlternateSetting > 0 или /dev/video* держит процесс кроме pipewire) или
микрофон пишет (/proc/asound/card*/pcm*c/sub*/status: state: RUNNING) — owner_present() отдаёт «на встрече …»,
decide() закрывает Chrome кодом 75 агенту и крону; человек в терминале и окно на экране владельца проходят.

Пути подменяются на временную папку, X не нужен (idle_ms подменён на «простой час»).

    python3 tests/test_owner_meeting_1209.py      # код 0 — всё прошло
"""
import os, sys, tempfile
from pathlib import Path

REPO = Path(os.environ.get("BH_DIR") or Path(__file__).resolve().parent.parent)
sys.path.insert(0, str(REPO))
import nightgate as n  # noqa: E402

FAILS = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + (f"  [{info}]" if info else ""), flush=True)
    if not cond:
        FAILS.append(name)


def w(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


root = Path(tempfile.mkdtemp(prefix="bh-meet-"))
asound, usb, dev, proc = root / "asound", root / "usb", root / "dev", root / "proc"
n.ASOUND_CAPTURE_GLOB = str(asound) + "/card*/pcm*c/sub*/status"
n.UVC_IFACE_GLOB = str(usb) + "/*:*"
n.VIDEO_DEV_GLOB = str(dev) + "/video*"
n.PROC_DIR = str(proc)
n.idle_ms = lambda: 3600 * 1000            # мышь не трогал час
n.desk_hold = lambda: ""                   # ручной замок не стоит
os.environ.pop("BH_OWNER_MEETING", None)

mic = asound / "card1/pcm0c/sub0/status"
w(mic, "closed\n")
w(asound / "card2/pcm0c/sub0/status", "closed\n")
w(asound / "card1/pcm0p/sub0/status", "state: RUNNING\n")      # воспроизведение (p) — не встреча
for k, v in {"bInterfaceClass": "0e\n", "bInterfaceSubClass": "02\n", "bAlternateSetting": " 0\n"}.items():
    w(usb / "4-3:1.1" / k, v)
for k, v in {"bInterfaceClass": "0e\n", "bInterfaceSubClass": "01\n", "bAlternateSetting": " 3\n"}.items():
    w(usb / "4-3:1.0" / k, v)                                  # интерфейс управления — не поток
w(dev / "video0", "")
video0 = str(dev / "video0")


def holder(pid, comm):
    d = proc / str(pid)
    (d / "fd").mkdir(parents=True, exist_ok=True)
    w(d / "comm", comm + "\n")
    os.symlink(video0, d / "fd" / "7")


holder(1515, "pipewire")                    # pipewire держит камеру всегда — это не встреча
holder(1600, "wireplumber")

AGENT = {"CLAUDECODE": "1", "BU_NAME": "default"}
CRON = {"BU_AGENT": "omni-tiktok", "BU_NAME": "default"}

# 1. Тишина: ничего не пишет, камеру держит только pipewire
check("тишина: owner_present пусто", n.owner_present() == "", n.owner_present())

# 2. Микрофон пишет
w(mic, "state: RUNNING\nowner_pid   : 1515\n")
r = n.owner_present()
check("микрофон RUNNING: на встрече", r.startswith("на встрече (камера/микрофон") and "микрофон пишет (card1)" in r, r)
ok, why = n.decide(AGENT, unit="tmux-spawn-x.scope", tty=False)
check("микрофон: агент получает отказ", not ok and "на встрече" in why, why)
ok, why = n.decide(CRON, unit="omni.service", tty=False)
check("микрофон: крон получает отказ", not ok and "на встрече" in why, why)
ok, why = n.decide({"BU_NAME": "default"}, unit="session-3.scope", tty=True)
check("микрофон: человек в терминале проходит", ok, why)
ok, why = n.decide(AGENT, unit="session-3.scope", tty=False)
check("микрофон: окно на экране владельца проходит", ok, why)
ok, why = n.decide({"BU_NAME": "tanya", **{k: v for k, v in AGENT.items() if k != "BU_NAME"}}, unit="x.scope", tty=False)
check("микрофон: чужой Chrome проходит", ok, why)
w(mic, "closed\n")

# 3. Камера: UVC-поток включён (так включает её pipewire, fuser видит только pipewire)
w(usb / "4-3:1.1/bAlternateSetting", " 8\n")
r = n.owner_present()
check("UVC alt 8: камера включена", "камера включена (поток 4-3:1.1)" in r and "микрофон пишет" not in r, r)
ok, why = n.decide(AGENT, unit="tmux-spawn-x.scope", tty=False)
check("камера: агент получает отказ", not ok and "на встрече" in why, why)
w(usb / "4-3:1.1/bAlternateSetting", " 0\n")
check("UVC alt 0: снова пусто", n.owner_present() == "", n.owner_present())

# 4. Камера: /dev/video0 открыт процессом кроме pipewire (zoom, ffmpeg, OBS напрямую)
holder(4242, "zoom")
r = n.owner_present()
check("video0 держит zoom: камера включена", "камера включена" in r and "zoom 4242" in r, r)
ok, why = n.decide(CRON, unit="omni.service", tty=False)
check("камера zoom: крон получает отказ", not ok, why)

# 5. Оба признака сразу
w(mic, "state: RUNNING\n")
r = n.owner_present()
check("оба признака в причине", "камера включена" in r and "микрофон пишет" in r, r)

# 6. Выключатель
os.environ["BH_OWNER_MEETING"] = "0"
check("BH_OWNER_MEETING=0 выключает признак", n.owner_present() == "", n.owner_present())
os.environ.pop("BH_OWNER_MEETING")

# 7. Мышь без встречи — прежняя причина
w(mic, "closed\n")
import shutil
shutil.rmtree(proc / "4242")
n.idle_ms = lambda: 30 * 1000
check("мышь 30 с назад: прежняя причина", n.owner_present() == "трогал мышь/клавиатуру 30 с назад", n.owner_present())

shutil.rmtree(root, ignore_errors=True)
print("ИТОГ:", "всё прошло" if not FAILS else f"провалы {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
