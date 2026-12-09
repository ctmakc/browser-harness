"""Признак встречи в nightgate.owner_present() (09.12).

09.12 14:54 агент взял Chrome владельца посреди видеовстречи: мышь он не трогал, простой > 10 мин.
Теперь «на встрече (камера/микрофон: …)», когда:
  * в pipewire (pw-dump) Video/Source или Audio/Source в state running связан с работающим потоком захвата
    браузера или звонилки (Chrome, Zoom, Teams…); то, что /dev/video0 открыт самим pipewire, встречей не считается;
  * или захват микрофона идёт: /proc/asound/card*/pcm*c/sub*/status = state: RUNNING;
  * или /dev/video* открыт процессом кроме pipewire.
decide() тогда закрывает Chrome кодом 75 агенту и крону; человек в терминале и окно на экране владельца проходят.

Пути и pw-dump подменяются (pw-dump → cat файла с JSON), X не нужен (idle_ms подменён на «простой час»).
Снимки повторяют живой pw-dump 09.12 14:58 (встреча в Chrome + запись MeetMind) и 15:06 (встреча кончилась).

    python3 tests/test_owner_meeting_1209.py      # код 0 — всё прошло
"""
import json, os, shutil, sys, tempfile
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
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


root = Path(tempfile.mkdtemp(prefix="bh-meet-"))
asound, usb, dev, proc, pwj = root / "asound", root / "usb", root / "dev", root / "proc", root / "pw.json"
n.ASOUND_CAPTURE_GLOB = str(asound) + "/card*/pcm*c/sub*/status"
n.UVC_IFACE_GLOB = str(usb) + "/*:*"
n.VIDEO_DEV_GLOB = str(dev) + "/video*"
n.PROC_DIR = str(proc)
n.PW_DUMP_CMD = ["cat", str(pwj)]
n.idle_ms = lambda: 3600 * 1000            # мышь не трогал час
n.desk_hold = lambda: ""                   # ручной замок не стоит
os.environ.pop("BH_OWNER_MEETING", None)


def node(i, cls, name, state, **props):
    return {"id": i, "type": "PipeWire:Interface:Node",
            "info": {"state": state, "props": {"media.class": cls, "node.name": name, **props}}}


def link(i, out, inp, state="active"):
    return {"id": i, "type": "PipeWire:Interface:Link",
            "info": {"output-node-id": out, "input-node-id": inp, "state": state}}


def pw(meeting, recorder=False):
    """Снимок pw-dump: источники всегда есть; meeting — Chrome забрал камеру и микрофон; recorder — MeetMind/pw-record."""
    st = "running" if (meeting or recorder) else "suspended"
    objs = [
        {"id": 50, "type": "PipeWire:Interface:Client", "info": {"props": {"application.name": "Chromium",
                                                                           "application.process.binary": "chrome"}}},
        node(126, "Video/Source", "v4l2_input.pci-0000_0a_00.3-usb-0_3_1.0", st),
        node(111, "Audio/Source", "alsa_input.usb-046d_Logitech_BRIO_61E37895-03.analog-stereo", st),
        node(76, "Audio/Source/Virtual", "easyeffects_source", st),
        node(267802, "Audio/Sink", "alsa_output.pci-0000_0a_00.4.analog-stereo", "running"),
    ]
    if meeting:
        objs += [node(147, "Stream/Input/Video", "chrome", "running", **{"client.id": 50}),
                 node(144, "Stream/Input/Audio", "Google Chrome input", "running",
                      **{"application.name": "Google Chrome input", "application.process.binary": "chrome"}),
                 link(900, 126, 147), link(901, 76, 144)]
    if recorder:
        objs += [node(186, "Stream/Input/Audio", "meetmind-video", "running",
                      **{"application.name": "meetmind-video", "application.process.binary": "gst-launch-1.0"}),
                 node(176, "Stream/Input/Video", "gst-launch-1.0", "running"),
                 node(171, "Stream/Input/Audio", "pw-record", "running", **{"application.name": "pw-record"}),
                 link(910, 111, 186), link(911, 126, 176), link(912, 267802, 171)]
    w(pwj, json.dumps(objs))


mic = asound / "card1/pcm0c/sub0/status"
w(mic, "closed\n")
w(asound / "card2/pcm0c/sub0/status", "closed\n")
w(asound / "card1/pcm0p/sub0/status", "state: RUNNING\n")      # воспроизведение (p) — не встреча
for k, v in {"bInterfaceClass": "0e\n", "bInterfaceSubClass": "02\n", "bAlternateSetting": " 0\n"}.items():
    w(usb / "4-3:1.1" / k, v)
w(dev / "video0", "")
video0 = str(dev / "video0")


def holder(pid, comm):
    d = proc / str(pid)
    (d / "fd").mkdir(parents=True, exist_ok=True)
    w(d / "comm", comm + "\n")
    os.symlink(video0, d / "fd" / "7")


holder(1515, "pipewire")                    # pipewire открыл камеру для клиента — сам по себе не встреча
holder(1600, "wireplumber")

AGENT = {"CLAUDECODE": "1", "BU_NAME": "default"}
CRON = {"BU_AGENT": "omni-tiktok", "BU_NAME": "default"}

# 1. Встречи нет (снимок 15:06): источники suspended, /dev/video0 держит pipewire — признак пустой
pw(meeting=False)
check("без встречи: owner_present пусто (pipewire держит video0)", n.owner_present() == "", n.owner_present())
ok, why = n.decide(AGENT, unit="tmux-spawn-x.scope", tty=False, t=None)
check("без встречи: отказ агенту не из-за встречи", "на встрече" not in why, why)

# 2. Встреча в Chrome (снимок 14:58): камера и микрофон у браузера
pw(meeting=True)
r = n.owner_present()
check("pw-dump: камера у chrome", r.startswith("на встрече (камера/микрофон") and "камера у chrome" in r, r)
check("pw-dump: микрофон у Google Chrome input", "микрофон у Google Chrome input" in r, r)
ok, why = n.decide(AGENT, unit="tmux-spawn-x.scope", tty=False)
check("встреча: агент получает отказ", not ok and "на встрече" in why and "встреча не кончится" in why, why)
ok, why = n.decide(CRON, unit="omni.service", tty=False)
check("встреча: крон получает отказ", not ok and "на встрече" in why, why)
ok, why = n.decide({"BU_NAME": "default"}, unit="session-3.scope", tty=True)
check("встреча: человек в терминале проходит", ok, why)
ok, why = n.decide(AGENT, unit="session-3.scope", tty=False)
check("встреча: окно на экране владельца проходит", ok, why)
ok, why = n.decide({"CLAUDECODE": "1", "BU_NAME": "tanya"}, unit="x.scope", tty=False)
check("встреча: чужой Chrome проходит", ok, why)

# 3. Только наш записыватель (MeetMind gst + pw-record с монитора колонок), без браузера и без RUNNING — не встреча
pw(meeting=False, recorder=True)
check("только записыватель MeetMind: пусто", n.owner_present() == "", n.owner_present())

# 4. Микрофон RUNNING в /proc/asound при пустом pipewire — встреча (запасной признак)
pw(meeting=False)
w(mic, "state: RUNNING\nowner_pid   : 1515\n")
r = n.owner_present()
check("asound RUNNING: микрофон пишет (card1)", "микрофон пишет (card1)" in r, r)
ok, why = n.decide(CRON, unit="omni.service", tty=False)
check("asound RUNNING: крон получает отказ", not ok and "на встрече" in why, why)
pw(meeting=True)
r = n.owner_present()
check("pw-dump + RUNNING: микрофон назван один раз", r.count("микрофон") == 2, r)   # «камера/микрофон» + «микрофон у»
w(mic, "closed\n")

# 5. pw-dump не отвечает: запасной признак — поток UVC-камеры в ядре
n.PW_DUMP_CMD = ["false"]
check("без pipewire, UVC alt 0: пусто", n.owner_present() == "", n.owner_present())
w(usb / "4-3:1.1/bAlternateSetting", " 8\n")
r = n.owner_present()
check("без pipewire, UVC alt 8: камера включена", "камера включена (поток 4-3:1.1)" in r, r)
w(usb / "4-3:1.1/bAlternateSetting", " 0\n")
n.PW_DUMP_CMD = ["cat", str(pwj)]

# 6. /dev/video0 открыт процессом кроме pipewire (камера напрямую)
pw(meeting=False)
holder(4242, "zoom")
r = n.owner_present()
check("video0 держит zoom: на встрече", "держит zoom 4242" in r, r)
shutil.rmtree(proc / "4242")

# 7. Выключатель
pw(meeting=True)
os.environ["BH_OWNER_MEETING"] = "0"
check("BH_OWNER_MEETING=0 выключает признак", n.owner_present() == "", n.owner_present())
os.environ.pop("BH_OWNER_MEETING")

# 8. Мышь без встречи — прежняя причина
pw(meeting=False)
n.idle_ms = lambda: 30 * 1000
check("мышь 30 с назад: прежняя причина", n.owner_present() == "трогал мышь/клавиатуру 30 с назад", n.owner_present())

shutil.rmtree(root, ignore_errors=True)
print("ИТОГ:", "всё прошло" if not FAILS else f"провалы {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
