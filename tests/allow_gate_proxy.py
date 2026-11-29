"""Подставное окно «Разрешить» для проверки (29.11): TCP-прокси перед своим headless Chrome.

Пока файла ALLOW нет, принятое подключение висит без ответа (как рукопожатие Chrome владельца,
ждущее клика «Разрешить»). Появился файл — байты идут в настоящий Chrome. Каждое принятое
подключение пишется строкой в COUNT: сколько раз «Chrome» показал бы новое окно.

python3 allow_gate_proxy.py <listen_port> <chrome_port> <allow_file> <count_file>
"""
import os, socket, sys, threading, time

lp, cp, allow, count = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]


def pipe(a, b):
    try:
        while (d := a.recv(65536)):
            b.sendall(d)
    except OSError:
        pass
    finally:
        for s in (a, b):
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass


def serve(c):
    with open(count, "a") as f:
        f.write(f"{time.strftime('%T')} connect\n")
    while not os.path.exists(allow):      # «окно Разрешить» висит
        time.sleep(0.2)
    u = socket.create_connection(("127.0.0.1", cp))
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    pipe(u, c)


srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", lp)); srv.listen(16)
while True:
    c, _ = srv.accept()
    threading.Thread(target=serve, args=(c,), daemon=True).start()
