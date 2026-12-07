"""Чужая вкладка не закрывается демоном (06.12.2026, инцидент bh-switchtab-hang-closes-owner-tab).

18:33: агент сделал switch_tab на вкладку владельца web.telegram.org/k/ (её открыл владелец, не демон),
Page.captureScreenshot завис на 60 с, ветка таймаута в демоне закрыла вкладку. Правило теперь одно: демон
закрывает только вкладки из self.created (созданные им), чужие только отцепляет.

Chrome владельца не нужен: свой headless Chrome на временном профиле, «чужие» вкладки открываются мимо демона
(/json/new, как владелец руками), зависание — вечный цикл на странице, BU_CALL_TIMEOUT=4.

    .venv/bin/python tests/test_foreign_tab_timeout_1206.py              # код 0 — всё прошло
    BH_TEST_DAEMON=/path/old/daemon.py .venv/bin/python tests/...        # контроль: старый демон должен провалить
"""
import json, os, shutil, socket, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DAEMON = os.environ.get("BH_TEST_DAEMON") or str(REPO / "daemon.py")
CHROME = shutil.which("google-chrome") or "/opt/google/chrome/chrome"
PY = sys.executable
TIMEOUT = 10   # не меньше: обработчик Page.loadEventFired в демоне держит чтение WS до 2 с на каждую загрузку
IDLE, SWEEP = 6, 2


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        name = self.path.strip("/").split("?")[0] or "page"
        body = f"<html><head><title>{name}</title></head><body><h1>{name}</h1></body></html>".encode()
        self.send_response(200); self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="bh-owntab-test-"))
    procs, fails = [], []
    name = f"bhtest-owntab-{os.getpid()}"
    sock = f"/tmp/bu-{name}.sock"

    def check(cond, what):
        print(("OK   " if cond else "FAIL ") + what, flush=True); cond or fails.append(what)

    hport, cport = free_port(), free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", hport), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{hport}"

    def tabs():
        return [t for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/list", timeout=5)) if t.get("type") == "page"]

    def alive(tid):
        return any(t["id"] == tid for t in tabs())

    def foreign(label):
        """Вкладка мимо демона — как вкладка, которую владелец открыл сам."""
        r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{cport}/json/new?{base}/{label}", method="PUT"), timeout=5)
        tid = json.load(r)["id"]; time.sleep(0.5); return tid

    daemon_env = {}

    def start_daemon(**extra):
        env = {**os.environ, "BU_NAME": name, "BU_CDP_WS": ws, "BU_CALL_TIMEOUT": str(TIMEOUT),
               "BU_AGENT_IDLE": str(IDLE), "BU_SWEEP_EVERY": str(SWEEP), **extra}
        for k in ("CLAUDE_CODE_SESSION_ID", "TMUX_PANE", "CODEX_THREAD_ID", "BU_AGENT", "BU_GUARD_CLOSE"):
            if k not in extra: env.pop(k, None)
        daemon_env.clear(); daemon_env.update(env)
        try: os.unlink(sock)   # сокет прошлого демона остаётся файлом — ждать нового
        except OSError: pass
        p = subprocess.Popen([PY, DAEMON], cwd=REPO, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(p)
        for _ in range(100):
            if os.path.exists(sock): break
            time.sleep(0.1)
        return p

    def stop_daemon(p):
        try:
            s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(sock); s.sendall(b'{"meta":"shutdown"}\n'); s.recv(100); s.close()
        except Exception: pass
        try: p.wait(15)
        except Exception: p.kill()

    def run(code, agent):
        e = {**daemon_env, "BU_AGENT": agent}
        src = f"import sys,time;sys.path.insert(0,{str(REPO)!r})\nfrom helpers import *\n" + code
        return subprocess.run([PY, "-c", src], cwd=REPO, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120).stdout

    hang = "js(\"setTimeout(()=>{for(;;){}},100)\");time.sleep(0.6)\n"
    try:
        procs.append(subprocess.Popen([CHROME, "--headless=new", f"--user-data-dir={tmp / 'prof'}", f"--remote-debugging-port={cport}",
                                       "--no-first-run", f"{base}/start"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        ws = None
        for _ in range(100):
            try: ws = json.load(urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/version", timeout=1))["webSocketDebuggerUrl"]; break
            except Exception: time.sleep(0.1)
        assert ws, "Chrome не поднялся"

        # --- Фаза А: обычный Chrome (как у Тани), без запрета явного закрытия ---
        d = start_daemon()
        # 1) сценарий инцидента: switch_tab на чужую вкладку + зависший скриншот
        tg = foreign("telegram-k")
        out = run("print('OWN',current_tab()['targetId'],flush=True)\n"
                  f"switch_tab({tg!r})\n" + hang +
                  "try: screenshot('/dev/null'); print('NOTIMEOUT')\nexcept Exception as e: print('ERR',e)", "agent-incident")
        own = next((l.split()[1] for l in out.splitlines() if l.startswith("OWN ")), None)
        time.sleep(1)
        check("timed out" in out, f"скриншот зависшей чужой вкладки упал по таймауту {TIMEOUT} с")
        check(alive(tg), "чужая вкладка (как web.telegram.org/k/ владельца) после таймаута жива")
        check(bool(own) and own != tg and not alive(own), "своя вкладка агента при этом закрыта (её создал демон)")
        # 2) своя вкладка (new_tab через демон) зависла → закрывается, как раньше
        out = run("t=new_tab(" + repr(base + "/agent-own") + ");print('NEW',t,flush=True)\n" + hang +
                  "try: screenshot('/dev/null'); print('NOTIMEOUT')\nexcept Exception as e: print('ERR',e)", "agent-own")
        new = next((l.split()[1] for l in out.splitlines() if l.startswith("NEW ")), None)
        time.sleep(1)
        if os.environ.get("BH_TEST_DEBUG"): print(out)
        check("timed out" in out and bool(new) and not alive(new), "своя зависшая вкладка (new_tab) после таймаута закрыта")
        # 3) простой агента на чужой вкладке → чужая жива, своя закрыта
        tg2 = foreign("owner-bank")
        out = run("print('OWN',current_tab()['targetId'],flush=True)\n" + f"switch_tab({tg2!r});print(js('document.title'))", "agent-idle")
        own2 = next((l.split()[1] for l in out.splitlines() if l.startswith("OWN ")), None)
        time.sleep(IDLE + 3 * SWEEP)
        check(alive(tg2) and bool(own2) and not alive(own2), "простой агента: чужая вкладка жива, своя закрыта")
        # 4) выход демона: агент стоит на чужой вкладке → после выхода она жива
        tg3 = foreign("owner-mail")
        run(f"switch_tab({tg3!r});print(js('document.title'))", "agent-exit")
        stop_daemon(d); time.sleep(1)
        check(alive(tg3) and alive(tg) and alive(tg2), "выход демона: все чужие вкладки живы")
        log_a = Path(f"/tmp/bu-{name}.log").read_text() if os.path.exists(f"/tmp/bu-{name}.log") else ""

        # --- Фаза Б: правило Chrome владельца (BU_GUARD_CLOSE=1): явный close_tab чужой вкладки отклоняется ---
        d = start_daemon(BU_GUARD_CLOSE="1")
        out = run(f"try: close_tab({tg3!r}); print('CLOSED')\nexcept Exception as e: print('REFUSED',e)", "agent-close")
        time.sleep(1)
        check("REFUSED" in out and alive(tg3), "Chrome владельца: close_tab чужой вкладки отклонён, вкладка жива")
        out = run(f"switch_tab({tg3!r})\ntry: cdp('Page.close'); print('CLOSED')\nexcept Exception as e: print('REFUSED',e)", "agent-pageclose")
        time.sleep(1)
        check("REFUSED" in out and alive(tg3), "Chrome владельца: Page.close на чужой вкладке отклонён")
        out = run("t=new_tab(" + repr(base + "/mine") + ");print('NEW',t,flush=True)\nwait_for_load();time.sleep(1.5)  # закрытие во время загрузки Chrome молча пропускает (и на старом демоне)\nclose_tab(t);print('CLOSED')", "agent-close")
        new2 = next((l.split()[1] for l in out.splitlines() if l.startswith("NEW ")), None)
        time.sleep(1)
        if os.environ.get("BH_TEST_DEBUG"): print(out)
        check("CLOSED" in out and bool(new2) and not alive(new2), "Chrome владельца: свою вкладку close_tab закрывает")
        out = run(f"try: heal_tab({tg3!r}); print('HEALED')\nexcept Exception as e: print('REFUSED',e)", "agent-heal")
        time.sleep(1)
        n_mail = sum(1 for t in tabs() if t.get("url", "").endswith("/owner-mail"))
        check("REFUSED" in out and alive(tg3) and n_mail == 1, "heal_tab чужой вкладки: не закрыл и второй такой не открыл")
        if os.environ.get("BH_TEST_DEBUG"): print(Path(f"/tmp/bu-{name}.log").read_text())
        stop_daemon(d)
        print("--- лог фазы А (строки про вкладки) ---")
        for l in log_a.splitlines():
            if "tab " in l or "timeout" in l: print("   ", l)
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
