"""Демон убирает свои брошенные вкладки (21.12.2026, владелец: «опять вижу кучу брошенных открытыми вкладок…
неплохо было бы прибирать за собой»; «кто-то параллельно с работой открывает пустую вкладку About Blank… болтается»).

Свой Chrome на своём Xvfb (не headless: там все вкладки «видимые»), временный профиль, правило Chrome владельца
(BU_GUARD_CLOSE=1). Сайты linkedin.com / accounts.google.com / royalbank.com подменены на локальную заглушку
(--host-resolver-rules), «вкладки владельца» открываются мимо демона (/json/new). BU_TAB_IDLE=40, BU_SWEEP_EVERY=1.

    /home/llm/Developer/browser-harness/.venv/bin/python tests/test_tab_idle_sweep_1221.py      # код 0 — всё прошло
    BH_TEST_DAEMON=/path/old/daemon.py …                                                         # старый демон проваливает
"""
import json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DAEMON = os.environ.get("BH_TEST_DAEMON") or str(REPO / "daemon.py")
CHROME = shutil.which("google-chrome") or "/opt/google/chrome/chrome"
PY = sys.executable
IDLE, SWEEP, BLANK = 40, 1, 5


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        name = self.path.strip("/").split("?")[0] or "page"
        title = ("\U0001F449 " if name.startswith("handoff") else "") + name
        body = f"<html><head><meta charset='utf-8'><title>{title}</title></head><body><h1>{name}</h1></body></html>".encode()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="bh-idle-test-"))
    procs, fails = [], []
    name = f"bhtest-idle-{os.getpid()}"
    sock = f"/tmp/bu-{name}.sock"

    def check(cond, what):
        print(("OK   " if cond else "FAIL ") + what, flush=True); cond or fails.append(what)

    hport, cport, disp = free_port(), free_port(), f":{90 + os.getpid() % 60}"
    srv = ThreadingHTTPServer(("127.0.0.1", hport), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{hport}"
    LI, GA, BANK = "http://www.linkedin.com", "http://accounts.google.com", "http://www.royalbank.com"

    def tabs():
        return [t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/list", timeout=5)) if t.get("type") == "page"]

    def alive(tid):
        return any(t["id"] == tid for t in tabs())

    def foreign(url):
        r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{cport}/json/new?{url}", method="PUT"), timeout=5)
        tid = json.load(r)["id"]; time.sleep(0.7); return tid

    def activate(tid):
        urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/activate/{tid}", timeout=5); time.sleep(0.5)

    daemon_env = {}

    def start_daemon(**extra):
        env = {**os.environ, "BU_NAME": name, "BU_CDP_WS": ws, "BU_CALL_TIMEOUT": "10", "BU_GUARD_CLOSE": "1",
               "BU_TAB_IDLE": str(IDLE), "BU_BLANK_IDLE": str(BLANK), "BU_SWEEP_EVERY": str(SWEEP), "BU_AGENT_IDLE": "3600",
               "BU_STATE_DIR": str(tmp / "state"), **extra}
        for k in ("CLAUDE_CODE_SESSION_ID", "TMUX_PANE", "CODEX_THREAD_ID", "BU_AGENT"):
            env.pop(k, None)
        daemon_env.clear(); daemon_env.update(env)
        try: os.unlink(sock)
        except OSError: pass
        p = subprocess.Popen([PY, DAEMON], cwd=REPO, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        for _ in range(100):
            if os.path.exists(sock): break
            time.sleep(0.1)
        return p

    def run(code, agent=None, cron=False):
        """cron=True — как таймер: свой процесс-хозяин (скрипт крона) без id агента, после скрипта он завершается."""
        e = {**daemon_env}
        if agent: e["BU_AGENT"] = agent
        src = f"import sys,time;sys.path.insert(0,{str(REPO)!r})\nfrom helpers import *\n" + code
        cmd = [PY, "-c", src]
        if cron:
            cmd = [PY, "-c", f"import subprocess,sys;sys.exit(subprocess.run({cmd!r}).returncode)"]
        return subprocess.run(cmd, cwd=REPO, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120).stdout

    def by_url(part):
        """Крон без BU_AGENT: current_tab() даёт id браузера, вкладку ищем по адресу."""
        for _ in range(20):
            t = next((t["id"] for t in tabs() if part in t.get("url", "")), None)
            if t: return t
            time.sleep(0.3)

    def grab(out, key):
        return next((l.split()[1] for l in out.splitlines() if l.startswith(key + " ")), None)

    try:
        procs.append(subprocess.Popen(["Xvfb", disp, "-screen", "0", "1280x900x24", "-nolisten", "tcp"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        time.sleep(1)
        rules = f"MAP www.linkedin.com 127.0.0.1:{hport}, MAP accounts.google.com 127.0.0.1:{hport}, MAP www.royalbank.com 127.0.0.1:{hport}"
        procs.append(subprocess.Popen([CHROME, f"--user-data-dir={tmp / 'prof'}", f"--remote-debugging-port={cport}",
                                       "--no-first-run", "--no-default-browser-check", "--disable-gpu", f"--host-resolver-rules={rules}",
                                       f"{base}/owner-start"], env={**os.environ, "DISPLAY": disp},
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        ws = None
        for _ in range(150):
            try: ws = json.load(urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/version", timeout=1))["webSocketDebuggerUrl"]; break
            except Exception: time.sleep(0.1)
        assert ws, "Chrome не поднялся"
        d = start_daemon()

        # Вкладки «владельца» — мимо демона: его LinkedIn и пустая about:blank
        own_li = foreign(f"{LI}/in/owner-profile")
        own_blank = foreign("about:blank")
        start_tab = next(t["id"] for t in tabs() if t["url"].endswith("/owner-start"))
        activate(start_tab)   # владелец смотрит на свою стартовую вкладку

        # 1) кроны без BU_AGENT: открыли чужой recent-activity и accountchooser и завершились, не убрав за собой
        out = run(f"open_url({LI + '/in/someone/recent-activity/all'!r});print('T',current_tab()['targetId'])", cron=True)
        li_tab = by_url('/in/someone/recent-activity')
        activate(start_tab)
        out = run(f"open_url({GA + '/accountchooser?continue=business'!r});print('T',current_tab()['targetId'])", cron=True)
        ga_tab = by_url('/accountchooser')
        activate(start_tab)
        time.sleep(3 * SWEEP + 1)
        check(bool(li_tab) and bool(ga_tab) and not alive(li_tab) and not alive(ga_tab),
              "процесс крона завершился — его вкладки (recent-activity, accountchooser) закрыты сразу, без ожидания простоя")
        # 1б) агент открыл свою вкладку и оставил её пустой — закрыта через BU_BLANK_IDLE, хотя сам агент жив
        out = run("print('OWN',current_tab()['targetId'])", "agent-blank")
        blank_tab = grab(out, "OWN")
        time.sleep(BLANK + 3 * SWEEP + 1)
        check(bool(blank_tab) and not alive(blank_tab), f"пустая about:blank агента закрыта через {BLANK} с простоя")
        # 2) агент: своя вкладка + new_tab на «👉» (передача) и банк, бросает без finish_task
        out = run(f"goto({base + '/agent-work'!r});wait_for_load()\nprint('OWN',current_tab()['targetId'])\n"
                  f"print('H',new_tab({base + '/handoff-form'!r}))\nprint('B',new_tab({BANK + '/signin'!r}))", "agent-a")
        a_own, a_hand, a_bank = grab(out, "OWN"), grab(out, "H"), grab(out, "B")
        activate(start_tab)
        # 3) агент работает в чужой вкладке (switch_tab на LinkedIn владельца), своя пустая about:blank болтается
        out = run("print('OWN',current_tab()['targetId'])\n" + f"switch_tab({own_li!r});print('URL',page_info()['url'])", "agent-b")
        b_blank = grab(out, "OWN")
        activate(start_tab)
        # 4) агент с finish_task: своя вкладка + new_tab, конец задачи
        out = run(f"goto({base + '/c-own'!r});print('OWN',current_tab()['targetId'])\nprint('N',new_tab({LI + '/feed/update/x'!r}))\n"
                  "finish_task();print('DONE')", "agent-c")
        c_own, c_new = grab(out, "OWN"), grab(out, "N")
        time.sleep(1.5)
        check("DONE" in out and bool(c_own) and not alive(c_own) and bool(c_new) and not alive(c_new),
              "finish_task закрыл свою вкладку агента и его new_tab сразу")
        activate(start_tab)

        ids = dict(a_own=a_own, a_hand=a_hand, a_bank=a_bank)
        check(all(ids.values()), f"вкладки созданы: {ids}")
        check(all(alive(t) for t in ids.values()), "до простоя все созданные вкладки живы " + str({k: alive(v) for k, v in ids.items()}))
        # 5) владелец смотрит на брошенную вкладку агента на LinkedIn — её не трогаем, пока смотрит
        watched = run(f"open_url({LI + '/feed/watched'!r});print('T',current_tab()['targetId'])", cron=True)
        w_tab = by_url('/feed/watched')
        activate(w_tab)
        time.sleep(IDLE + 4 * SWEEP)
        check(not alive(a_own), "своя вкладка агента без вызовов закрыта по простою")
        check(not alive(b_blank), "пустая своя about:blank агента, работавшего в чужой вкладке, закрыта")
        check(alive(a_hand), "вкладка-передача «👉» оставлена владельцу")
        check(alive(a_bank), "вкладка банка (royalbank.com) оставлена владельцу")
        check(alive(w_tab), "вкладка агента на LinkedIn, на которую владелец смотрит сейчас, не закрыта")
        check(alive(own_li) and alive(own_blank) and alive(start_tab), "вкладки владельца (его LinkedIn, его about:blank, стартовая) живы")
        # агент b продолжает работу в чужой вкладке после уборки своей пустой
        out = run("print('URL',page_info()['url'])", "agent-b")
        check("owner-profile" in out, "агент b после уборки своей пустой вкладки работает дальше в своей текущей")
        activate(start_tab)
        time.sleep(3 * SWEEP + 1)
        check(not alive(w_tab), "владелец ушёл с вкладки умершего крона — закрыта")

        # 6) перезапуск демона (kill -9, без уборки): брошенное прошлым демоном убирает новый
        out = run(f"open_url({LI + '/404'!r});print('T',current_tab()['targetId'])", "agent-orphan")
        orphan = by_url('linkedin.com/404')
        activate(start_tab)
        time.sleep(2 * SWEEP + 0.5)   # список своих вкладок записан на диск
        d.send_signal(signal.SIGKILL); d.wait(5)
        print("orphan", orphan, [t["url"] for t in tabs()])
        check(alive(orphan), "после kill -9 демона брошенная вкладка ещё висит")
        d = start_daemon()
        run("print(1)")   # демон подключился
        time.sleep(IDLE + 4 * SWEEP)
        check(not alive(orphan), "новый демон закрыл вкладку, брошенную прошлым (created-<имя>.json)")
        check(alive(own_li) and alive(own_blank), "вкладки владельца после перезапуска демона живы")

        log = Path(f"/tmp/bu-{name}.log").read_text() if os.path.exists(f"/tmp/bu-{name}.log") else ""
        print("--- лог демона (уборка) ---")
        for l in log.splitlines():
            if "idle_sweep" in l or "finish_task" in l or "tab " in l: print("   ", l)
        try:
            s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(sock); s.sendall(b'{"meta":"shutdown"}\n'); s.recv(100); s.close()
        except Exception: pass
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
                try: p.wait(5)
                except Exception: p.kill()
        for f in (sock, f"/tmp/bu-{name}.pid", f"/tmp/bu-{name}.log"):
            try: os.unlink(f)
            except OSError: pass
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    print("ИТОГ:", "всё прошло" if not fails else f"не прошло {len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
