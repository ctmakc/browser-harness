"""30.11: записи ожидания «Разрешить» и надгробия умерших демонов (allow_sweep.py), без экрана.
python3 -m pytest tests/test_allow_sweep_1130.py
Экранная часть (настоящее окно Chrome на своём Xvfb) — tests/allow_orphan_e2e.sh."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BH_STATE_DIR"] = tempfile.mkdtemp()
os.environ.pop("BH_ALLOW_DISPLAY", None)
import allow_sweep as a  # noqa: E402

WS = "ws://127.0.0.1:45555/devtools/browser/aaa"


def _dead_pid():
    p = subprocess.Popen(["true"]); p.wait()
    return p.pid


def test_live_record_is_not_tombstone():
    a.write_wait("t1", os.getpid(), WS)
    assert a._alive(a.read_wait("t1"))
    assert not [w for w in a.tombstones(45555) if w["name"] == "t1"]
    assert not any(c.startswith("wait:t1:") for c in a.waiting_clients(45555))  # свой pid исключён
    a.clear_wait("t1", os.getpid())
    assert a.read_wait("t1") is None


def test_dead_record_is_tombstone_and_blocks_without_screen():
    pid = _dead_pid()
    a.write_wait("t2", os.getpid(), WS)
    rec = a.read_wait("t2"); rec["pid"] = pid
    a._wait_path("t2").write_text(__import__("json").dumps(rec))
    assert [w["name"] for w in a.tombstones(45555)] == ["t2"]
    # Порт не Chrome владельца и свой экран не задан → экран не трогаем, подключение не пускаем (75 у вызывающего).
    why = a.before_connect("t2", WS)
    assert why and "BH_ALLOW_DISPLAY" in why
    assert a.read_wait("t2") is not None
    a.clear_wait("t2")


def test_tombstone_from_previous_chrome_is_dropped():
    pid = _dead_pid()
    a.write_wait("t3", os.getpid(), WS)
    rec = a.read_wait("t3"); rec["pid"] = pid
    a._wait_path("t3").write_text(__import__("json").dumps(rec))
    # Chrome перезапущен — другой адрес на том же порту: старых окон в нём нет.
    assert a.before_connect("t3", "ws://127.0.0.1:45555/devtools/browser/bbb") is None
    assert a.read_wait("t3") is None


def test_port_of():
    assert a.port_of(WS) == 45555
    assert a.port_of("") is None


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok", k)
