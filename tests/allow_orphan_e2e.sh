#!/usr/bin/env bash
# Проверка 30.11 «осиротевшие окна Разрешить» (инцидент owner-chrome-allow-orphan-queue-1130).
# Настоящий Chrome 153 на своём профиле и своём невидимом экране Xvfb: в Local State включена удалённая отладка
# (devtools.remote_debugging.user-enabled, как у Chrome владельца), поэтому каждое WS-подключение даёт НАСТОЯЩЕЕ
# окно «Разрешить удалённую отладку?». Chrome владельца (:9222), его дисплей и живой демон default не трогаются:
# BU_CDP_WS — порт тестового Chrome, BH_ALLOW_DISPLAY — тестовый экран, BH_STATE_DIR — своя папка состояния.
# Сценарии: демон умирает в ожидании ответа (SIGTERM, истёк BU_ALLOW_WAIT, SIGKILL) — старый код (живой ecdbba9)
# и новый рядом; после каждого — сколько окон «Разрешить» осталось в Chrome (считаем, закрывая их «Отменой»).
# Запуск: bash tests/allow_orphan_e2e.sh [папка_для_журналов]
set -uo pipefail
WT="$(cd "$(dirname "$0")/.." && pwd)"
T="${1:-$(mktemp -d)}"; mkdir -p "$T/bin" "$T/state"
PY=/home/llm/Developer/browser-harness/.venv/bin/python3
DISP=:$(( 70 + RANDOM % 20 ))
NAME=orphantest
export BH_STATE_DIR="$T/state" BH_ALLOW_DISPLAY=$DISP DISPLAY=$DISP
rm -rf "$T/prof" "$T/old"; mkdir -p "$T/prof" "$T/old"
echo '{"devtools":{"remote_debugging":{"user-enabled":true}}}' > "$T/prof/Local State"
git -C "$WT" archive ecdbba9 | tar -x -C "$T/old"          # старый код = живой харнесс на 30.11
printf '#!/bin/sh\necho "$(date +%%T) $*" >> %s/incidents.log\n' "$T" > "$T/bin/incident"
printf '#!/bin/sh\necho "$(date +%%T) $*" >> %s/notify.log\n' "$T" > "$T/bin/chrome-allow"
chmod +x "$T"/bin/*

Xvfb $DISP -screen 0 1400x1000x24 -nolisten tcp >"$T/xvfb.log" 2>&1 & XVFB=$!
sleep 1
/opt/google/chrome/chrome --user-data-dir="$T/prof" --no-first-run --no-default-browser-check --lang=ru --force-dark-mode \
  --password-store=basic --window-size=1300,900 --window-position=0,0 about:blank >"$T/chrome.log" 2>&1 & CHROME=$!
for _ in $(seq 50); do [[ -s "$T/prof/DevToolsActivePort" ]] && break; sleep 0.2; done
WS="ws://127.0.0.1:$(sed -n 1p "$T/prof/DevToolsActivePort")$(sed -n 2p "$T/prof/DevToolsActivePort")"
PORT=$(sed -n 1p "$T/prof/DevToolsActivePort")
cleanup() {
  [[ -f /tmp/bu-$NAME.pid ]] && kill "$(cat /tmp/bu-$NAME.pid)" 2>/dev/null
  kill $CHROME 2>/dev/null; sleep 1; kill $XVFB 2>/dev/null; rm -f /tmp/bu-$NAME.{sock,pid,log}
}
trap cleanup EXIT
echo "тестовый Chrome pid $CHROME, порт $PORT, экран $DISP; Chrome владельца :9222 не трогаем"

# Сколько окон «Разрешить» стоит в очереди: закрываем «Отменой» по одному, пока окна нет 2 с.
count_prompts() {
  /usr/bin/python3 - <<PY
import sys, time; sys.path.insert(0, "$WT"); import allow_sweep as a
sc = a.Screen("$DISP"); n = 0; gone = None
while n < 300:
    h = sc.find(False)
    if not h:
        gone = gone or time.time()
        if time.time() - gone >= 2: break
        time.sleep(0.3); continue
    gone = None; sc.cancel(*h); n += 1; time.sleep(0.8)
print(n)
PY
}
shown() { /usr/bin/python3 -c "import sys; sys.path.insert(0, '$WT'); import allow_sweep as a; print('да' if a.Screen('$DISP').find(False) else 'нет')"; }

# Демон из папки $1 с BU_ALLOW_WAIT=$2 (в фоне); ждём, пока он позовёт «Разрешить» (окно на экране).
start_daemon() {
  rm -f /tmp/bu-$NAME.log
  ( cd "$1" && env BU_NAME=$NAME BU_OWNER_LIKE=1 BU_CDP_WS="$WS" BU_ALLOW_WAIT="$2" BH_INCIDENT="$T/bin/incident" \
      BU_CHROME_ALLOW="$T/bin/chrome-allow" "$PY" daemon.py >>"$T/daemon-out.log" 2>&1 ) &
  for _ in $(seq 60); do [[ "$(shown)" == да ]] && break; sleep 0.3; done
  sleep 0.5
}
gate() { ( cd "$1" && env BU_NAME=$NAME BU_OWNER_LIKE=1 BU_CDP_WS="$WS" BH_INCIDENT="$T/bin/incident" /usr/bin/python3 -I admin.py allow-gate ); }
dpid() { cat /tmp/bu-$NAME.pid 2>/dev/null; }
wait_gone() { for _ in $(seq 100); do kill -0 "$1" 2>/dev/null || return 0; sleep 0.2; done; }

echo "до опыта окон «Разрешить» в тестовом Chrome: $(count_prompts)"
for code in old new; do
  D=$([[ $code == old ]] && echo "$T/old" || echo "$WT")
  echo "== $code ($([[ $code == old ]] && echo 'живой ecdbba9' || echo "ветка $(git -C "$WT" rev-parse --short HEAD)"))"
  start_daemon "$D" 900; p=$(dpid); echo "   демон $p ждёт «Разрешить» (окно на экране: $(shown)); kill -TERM"
  kill -TERM "$p"; wait_gone "$p"; sleep 1
  echo "   1) смерть по SIGTERM в ожидании → осталось окон: $(count_prompts)"
  start_daemon "$D" 10; p=$(dpid); echo "   демон $p ждёт «Разрешить» c BU_ALLOW_WAIT=10 с"
  wait_gone "$p"; sleep 1
  echo "   2) истёк срок ожидания → осталось окон: $(count_prompts)"
  start_daemon "$D" 900; p=$(dpid); kill -KILL "$p"; wait_gone "$p"; rm -f /tmp/bu-$NAME.pid
  echo "   3) SIGKILL (finally не выполнится) → окно на экране: $(shown); ворота обёртки:"
  gate "$D" 2>&1 | sed 's/^/      /'; echo "      allow-gate rc=${PIPESTATUS[0]}"
  echo "      после ворот осталось окон: $(count_prompts)"
done

echo "== new: SIGKILL, а следующий демон стартует напрямую (без обёртки) — сам убирает сироту и ждёт свой ответ"
start_daemon "$WT" 900; p=$(dpid); kill -KILL "$p"; wait_gone "$p"; rm -f /tmp/bu-$NAME.pid
start_daemon "$WT" 900; p2=$(dpid)
/usr/bin/python3 - <<PY
import os, sys, time; sys.path.insert(0, "$WT"); import allow_sweep as a
sc = a.Screen("$DISP"); t0 = time.time(); tries = 0
# Как владелец: жмём «Разрешить», пока демон не подключится. Окно может дорисовываться и переезжать,
# а нажатие в первые ~0,5 с после показа Chrome игнорирует.
while time.time() - t0 < 30 and not os.path.exists("/tmp/bu-$NAME.sock"):
    h = sc.find(False)
    if h:
        time.sleep(1.0); h = sc.find(False)
        if h: sc.ca.click_at(sc.d, *h); tries += 1
    time.sleep(1.5)
print(f"   нажатий «Разрешить»: {tries}")
PY
for _ in $(seq 50); do [[ -S /tmp/bu-$NAME.sock ]] && break; sleep 0.2; done
cp /tmp/bu-$NAME.log "$T/direct-daemon.log" 2>/dev/null
echo "   демон $p2 после «Разрешить» подключён: $([[ -S /tmp/bu-$NAME.sock ]] && echo да || echo нет); окон осталось: $(count_prompts)"
echo "   запись ожидания после рукопожатия: $(ls "$T/state"/allow-wait-*.json 2>/dev/null || echo нет)"
kill -TERM "$p2"; wait_gone "$p2"

echo "== new: защита живого — сирота от чужого клиента + живой ждущий демон: уборка ничего не жмёт"
/usr/bin/python3 - "$PORT" <<'PY'
import socket, sys, time
from urllib.request import urlopen
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
s.sendall(b"GET /devtools/browser HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
time.sleep(2); s.close()
PY
start_daemon "$WT" 900; p3=$(dpid)
/usr/bin/python3 "$WT/allow_sweep.py" sweep --port "$PORT" --name $NAME | sed 's/^/   sweep: /'
sleep 1; echo "   ждущий демон $p3 жив после уборки: $(kill -0 "$p3" 2>/dev/null && echo да || echo нет)"
kill -TERM "$p3"; wait_gone "$p3"; sleep 1
echo "   после его выхода (он сам снимает своё окно и сироту перед ним) осталось окон: $(count_prompts)"

echo "== new: надгробие + чужой клиент ждёт ответа → ворота не пускают новое подключение (код 75, новых окон нет)"
start_daemon "$WT" 900; p=$(dpid); kill -KILL "$p"; wait_gone "$p"; rm -f /tmp/bu-$NAME.pid
/usr/bin/python3 - "$PORT" <<'PY' &
import socket, sys, time
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
s.sendall(b"GET /devtools/browser HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
time.sleep(8)
PY
RAW=$!; sleep 1
gate "$WT" 2>&1 | sed 's/^/      /'; echo "      allow-gate rc=${PIPESTATUS[0]}"
wait $RAW; sleep 1
echo "   чужой клиент ушёл, его окно и сирота — в очереди; ворота снова:"
gate "$WT" 2>&1 | sed 's/^/      /'; echo "      allow-gate rc=${PIPESTATUS[0]}; осталось окон: $(count_prompts)"
# ВНИМАНИЕ 30.11: этот сценарий окон пока не воспроизводит (подставной путь /devtools/browser без id — Chrome окно
# не держит; с настоящим путём прогон завис, не разобрано). Уборку очереди из нескольких окон подтверждал ручной опыт.
echo "== очередь сирот как 30.11 (там 73): 5 подключений, брошенных до ответа → страховочная уборка (окон не воспроизводит, см. комментарий)"
for _ in 1 2 3 4 5; do
/usr/bin/python3 - "$PORT" <<'PY'
import socket, sys, time
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
s.sendall(b"GET /devtools/browser HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
time.sleep(4); s.close()   # окно Chrome рисует не сразу; демоны ждут ≥ 6 с
PY
done
echo "   окно на экране: $(shown)"
/usr/bin/python3 -I "$WT/allow_sweep.py" sweep --port "$PORT" --name $NAME | sed 's/^/   sweep: /'
echo "   после уборки осталось окон: $(count_prompts)"
echo "журнал уборки: $T/state/allow-sweep.log"; sed 's/^/   /' "$T/state/allow-sweep.log"
