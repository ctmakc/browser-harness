"""29.11: одна запись в инциденты на ночь про ожидание «Разрешить» и разбор ночи.
python3 -m pytest tests/test_allow_once_1129.py  (или просто python3 tests/test_allow_once_1129.py)"""
import datetime as dt
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_night_key():
    import admin
    assert admin._night_key(dt.datetime(2026, 11, 28, 23, 41)) == "2026-11-28"
    assert admin._night_key(dt.datetime(2026, 11, 29, 3, 0)) == "2026-11-28"
    assert admin._night_key(dt.datetime(2026, 11, 29, 23, 1)) == "2026-11-29"


def test_one_incident_per_night():
    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "inc.log")
        fake = os.path.join(d, "inc.sh")
        open(fake, "w").write(f"#!/bin/sh\necho \"$*\" >> {log}\n"); os.chmod(fake, 0o755)
        code = ("import admin;"
                "print(admin.note_allow_pending('unittest-allow', 1), admin.note_allow_pending('unittest-allow', 1))")
        env = {**os.environ, "HOME": d, "BH_INCIDENT": fake}
        out = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             env=env, capture_output=True, text=True, check=True).stdout.split()
        assert out == ["True", "False"], out
        lines = open(log).read().splitlines()
        assert len(lines) == 1 and "owner-chrome-allow-pending-" in lines[0]


def test_pending_pid_other_profile():
    """PID из pid-файла принадлежит демону другого профиля → ожиданием «Разрешить» не считается."""
    import admin
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "daemon.py"],
                         env={**os.environ, "BU_NAME": "someone-else"})
    try:
        pid_path = admin._paths("unittest-allow")[1]
        open(pid_path, "w").write(str(p.pid))
        assert admin._pending_pid("unittest-allow") is None
        assert admin._pending_pid("someone-else") is None  # у него свой pid-файл, наш не про него
    finally:
        p.kill(); os.unlink(pid_path)


if __name__ == "__main__":
    test_night_key(); test_one_incident_per_night(); test_pending_pid_other_profile(); print("ok")
