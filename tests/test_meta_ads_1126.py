"""Проверка meta_ads_tab / meta_graph / meta_graph_token и уборки Ads Manager в демоне (26.11.2026).

Chrome владельца не нужен: поднимается свой headless Chrome на временном профиле, adsmanager.facebook.com и
graph.facebook.com подменены (--host-resolver-rules) локальной HTTPS-заглушкой, демон — отдельный BU_NAME.
Все процессы гасятся по своим PID.

    .venv/bin/python tests/test_meta_ads_1126.py        # код 0 — всё прошло
"""
import json, os, shutil, signal, socket, ssl, subprocess, sys, tempfile, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CHROME = shutil.which("google-chrome") or "/opt/google/chrome/chrome"
TOKEN = "EAAtestTOKEN" + "x" * 24
IDLE, SWEEP = 20, 3          # ускоренные ADS_IDLE / SWEEP_EVERY для теста
PY = sys.executable


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.headers.get("Host", "").startswith("graph."):
            body = json.dumps({"path": self.path.split("?")[0], "token_ok": f"access_token={TOKEN}" in self.path,
                               "data": [{"id": "1"}],
                               "paging": {"next": f"https://graph.facebook.com/v23.0/x?access_token={TOKEN}&after=a"}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", "*"))
            self.send_header("Access-Control-Allow-Credentials", "true")
        else:
            body = f'<html><head><title>Ads Manager stub</title></head><body><script>window.__accessToken="{TOKEN}"</script></body></html>'.encode()
            self.send_response(200); self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="bh-meta-test-"))
    procs = []
    name = f"bhtest-meta-{os.getpid()}"
    fails = []

    def check(cond, what):
        print(("OK   " if cond else "FAIL ") + what); cond or fails.append(what)

    try:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", tmp / "k.pem",
                        "-out", tmp / "c.pem", "-days", "1", "-subj", "/CN=stub"], check=True, capture_output=True)
        hport, cport = free_port(), free_port()
        srv = ThreadingHTTPServer(("127.0.0.1", hport), Stub)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        procs.append(subprocess.Popen([CHROME, "--headless=new", f"--user-data-dir={tmp / 'prof'}", f"--remote-debugging-port={cport}",
                                       "--no-first-run", "--ignore-certificate-errors",
                                       f"--host-resolver-rules=MAP adsmanager.facebook.com 127.0.0.1:{hport}, MAP graph.facebook.com 127.0.0.1:{hport}",
                                       "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for _ in range(50):
            try: ws = json.load(urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/version", timeout=1))["webSocketDebuggerUrl"]; break
            except Exception: time.sleep(0.2)
        env = {**os.environ, "BU_NAME": name, "BU_CDP_WS": ws, "BU_ADS_IDLE": str(IDLE), "BU_SWEEP_EVERY": str(SWEEP)}
        for k in ("CLAUDE_CODE_SESSION_ID", "TMUX_PANE", "CODEX_THREAD_ID", "BU_AGENT"): env.pop(k, None)
        procs.append(subprocess.Popen([PY, "daemon.py"], cwd=REPO, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for _ in range(50):
            if os.path.exists(f"/tmp/bu-{name}.sock"): break
            time.sleep(0.2)

        def ads():
            return sum(1 for t in json.load(urllib.request.urlopen(f"http://127.0.0.1:{cport}/json/list"))
                       if t.get("url", "").startswith("https://adsmanager.facebook.com"))

        def run(code, agent="test-agent", wait=True):
            e = {**env, **({"BU_AGENT": agent} if agent else {})}
            src = f"import sys,time;sys.path.insert(0,{str(REPO)!r})\nfrom helpers import *\n" + code
            p = subprocess.Popen([PY, "-c", src], cwd=REPO, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if wait:
                out = p.communicate(timeout=120)[0]; return out
            procs.append(p); return p

        # 1) токен: вкладка закрыта до возврата
        out = run("t=meta_graph_token(act=371009407);print('TOK',len(t)==len(%r));print('ADS',sum('adsmanager' in x['url'] for x in list_tabs()))" % TOKEN)
        check("TOK True" in out and "ADS 0" in out, "meta_graph_token отдаёт токен, вкладок Ads Manager после — 0")
        # 2) Graph GET изнутри страницы, токен в paging вычищен, POST отклонён
        out = run("r=meta_graph('act_1/campaigns',act=1,fields='name');print('R',r['token_ok'],r['paging']['next'])\n"
                  "try: meta_graph('act_1/campaigns',method='POST')\nexcept ValueError: print('POST_REJECTED')")
        check("R True" in out and TOKEN not in out and "access_token=X" in out, "meta_graph: GET идёт с токеном страницы, в ответе токена нет")
        check("POST_REJECTED" in out, "meta_graph: POST отклонён")
        check(ads() == 0, "после meta_graph вкладок Ads Manager — 0")
        # 3) отдельный browser context (как mstinnova)
        out = run("c=cdp('Target.createBrowserContext')['browserContextId']\nwith meta_ads_tab(act=1,context=c) as m: print('IN',m.get('me')['token_ok'])")
        check("IN True" in out and ads() == 0, "meta_ads_tab в отдельном контексте: читает и закрывает")
        # 4) SIGTERM закрывает вкладку сразу
        p = run("with meta_ads_tab(act=1):\n    print('OPEN',flush=True);time.sleep(300)", wait=False)
        p.stdout.readline(); time.sleep(1); n_open = ads(); p.send_signal(signal.SIGTERM); p.wait(10); time.sleep(1)
        check(n_open == 1 and ads() == 0, "SIGTERM: вкладка закрыта в finally")
        # 5) kill -9 скрипта без агента в отдельном контексте → демон закрывает через IDLE
        p = run("c=cdp('Target.createBrowserContext')['browserContextId']\nwith meta_ads_tab(act=1,context=c):\n    print('OPEN',flush=True);time.sleep(300)", agent=None, wait=False)
        p.stdout.readline(); p.kill(); p.wait(); t0 = time.time()
        while ads() and time.time() - t0 < IDLE + 4 * SWEEP: time.sleep(1)
        el = time.time() - t0
        check(ads() == 0 and IDLE - 2 <= el <= IDLE + 4 * SWEEP, f"kill -9: демон закрыл брошенную вкладку через {el:.0f} с (ADS_IDLE={IDLE})")
        # 6) вкладка, к которой обращаются, живёт; вкладку не от демона (как у владельца) демон не трогает
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{cport}/json/new?https://adsmanager.facebook.com/adsmanager/manage/campaigns?owner=1", method="PUT"))
        run("goto('https://adsmanager.facebook.com/adsmanager/manage/campaigns?active=1');wait_for_load()", agent="active")
        for _ in range(3):
            time.sleep(IDLE * 0.6); run("js('1')", agent="active")
        check(ads() == 2, f"вкладка с обращениями живёт {IDLE * 1.8:.0f} с > ADS_IDLE, вкладка владельца на месте")
        time.sleep(IDLE + 3 * SWEEP)
        check(ads() == 1, "после простоя демон закрыл вкладку агента, вкладка владельца осталась")
        log = Path(f"/tmp/bu-{name}.log").read_text()
        check("ads_sweep:" in log and TOKEN not in log, "в логе демона есть ads_sweep, токена нет")
    finally:
        try:
            s = socket.socket(socket.AF_UNIX); s.settimeout(3); s.connect(f"/tmp/bu-{name}.sock"); s.sendall(b'{"meta":"shutdown"}\n'); s.recv(100); s.close()
        except Exception: pass
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
                try: p.wait(5)
                except Exception: p.kill()
        for f in (f"/tmp/bu-{name}.sock", f"/tmp/bu-{name}.pid", f"/tmp/bu-{name}.log"):
            try: os.unlink(f)
            except OSError: pass
        shutil.rmtree(tmp, ignore_errors=True)
    print("ИТОГ:", "всё прошло" if not fails else f"не прошло {len(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
