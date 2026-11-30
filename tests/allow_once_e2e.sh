#!/usr/bin/env bash
# Проверка 29.11 «одно окно Разрешить»: свой headless Chrome + подставное окно (allow_gate_proxy.py),
# запуски как у таймера (systemd oneshot). Chrome владельца, его профиль default и живые /tmp/bu-default.* не трогаются;
# инциденты и chrome-allow подменены записью в файл; uv подменён прямым запуском python (живую venv не синкаем).
# Запуск: bash tests/allow_once_e2e.sh [папка_для_журналов]
set -uo pipefail
export LC_NUMERIC=C
WT="$(cd "$(dirname "$0")/.." && pwd)"
T="${1:-$(mktemp -d)}"; mkdir -p "$T/bin"
PY=/home/llm/Developer/browser-harness/.venv/bin/python3
CP=9473; LP=9474; NAME=allowtest
rm -f "$T"/{allow,connects.log,incidents.log,notify.log,rc.log} ~/.local/state/browser-harness/allow-pending-$NAME.stamp
cat > "$T/bin/uv" <<SH
#!/bin/sh
[ "\$1" = run ] && shift
exec $PY "\$@"
SH
printf '#!/bin/sh\necho "$(date +%%T) $*" >> %s/incidents.log\n' "$T" > "$T/bin/incident"
printf '#!/bin/sh\necho "$(date +%%T) $*" >> %s/notify.log\n' "$T" > "$T/bin/chrome-allow"
chmod +x "$T"/bin/*

google-chrome-stable --headless=new --user-data-dir="$T/prof" --remote-debugging-port=$CP --no-first-run about:blank >/dev/null 2>&1 &
CHROME=$!
for _ in $(seq 50); do WS=$(curl -s 127.0.0.1:$CP/json/version | $PY -c 'import json,sys;print(json.load(sys.stdin)["webSocketDebuggerUrl"])' 2>/dev/null) && break; sleep 0.2; done
WS="${WS/:$CP/:$LP}"
$PY "$WT/tests/allow_gate_proxy.py" $LP $CP "$T/allow" "$T/connects.log" & PROXY=$!
cleanup() {
  [[ -f /tmp/bu-$NAME.pid ]] && kill "$(cat /tmp/bu-$NAME.pid)" 2>/dev/null
  kill $PROXY $CHROME 2>/dev/null; sleep 1; rm -f /tmp/bu-$NAME.{sock,pid}
}
trap cleanup EXIT

ENVS=(--setenv=BH_STATE_DIR="$T/state" --setenv=BU_NAME=$NAME --setenv=BU_OWNER_LIKE=1 --setenv=BU_CDP_WS="$WS" --setenv=BH_INCIDENT="$T/bin/incident"
      --setenv=BU_CHROME_ALLOW="$T/bin/chrome-allow" --setenv=BU_ALLOW_WAIT=900 --setenv=PATH="$T/bin:/usr/bin:/bin"
      --setenv=HOME="$HOME" --setenv=XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}")
timer_run() {   # один «проход таймера»: oneshot-юнит, после выхода systemd гасит всю его группу процессов
  local t0=$(date +%s.%N)
  systemd-run --user --wait --quiet --collect -p Type=oneshot -p WorkingDirectory="$WT" "${ENVS[@]}" \
    /bin/sh -c "echo 'print(\"PAGE\", page_info().get(\"url\"))' | $PY -c \"import sys; sys.path.insert(0, '$WT'); import run; run.main()\" >> $T/out.log 2>&1; echo \$? >> $T/rc.log"
  printf '%s rc=%s %.1fs daemon_pid=%s sock=%s\n' "$1" "$(tail -1 $T/rc.log)" "$(echo "$(date +%s.%N) - $t0" | bc)" \
    "$(cat /tmp/bu-$NAME.pid 2>/dev/null || echo -)" "$([[ -S /tmp/bu-$NAME.sock ]] && echo yes || echo no)"
}

echo "== 1. Окно «Разрешить» висит (экран заблокирован): три прохода таймера"
timer_run "проход 1"; timer_run "проход 2"; timer_run "проход 3"
echo "   подключений к Chrome (= окон «Разрешить»): $(wc -l < $T/connects.log)"
echo "   записей в инциденты: $(wc -l < $T/incidents.log 2>/dev/null || echo 0)"
echo "   ворота обёртки (admin.py allow-gate):"
env BU_NAME=$NAME BU_OWNER_LIKE=1 BU_CDP_WS="$WS" BH_INCIDENT="$T/bin/incident" /usr/bin/python3 -I "$WT/admin.py" allow-gate; echo "   allow-gate rc=$?"
echo "   записей в инциденты после ворот: $(wc -l < $T/incidents.log)"

echo "== 2. «Разрешить» нажато: подключение живое, проходы таймера"
touch "$T/allow"
for _ in $(seq 50); do [[ -S /tmp/bu-$NAME.sock ]] && break; sleep 0.2; done
timer_run "проход 4"; timer_run "проход 5"; timer_run "проход 6"
echo "   подключений к Chrome всего: $(wc -l < $T/connects.log) (было 1 → новых окон нет, если 1)"
echo "   демон после проходов жив: $(ps -o pid=,etime= -p "$(cat /tmp/bu-$NAME.pid)" 2>/dev/null) группа: $(cut -d/ -f6- /proc/$(cat /tmp/bu-$NAME.pid)/cgroup 2>/dev/null)"
echo "   allow-gate при живом подключении: $(env BU_NAME=$NAME BU_OWNER_LIKE=1 BU_CDP_WS="$WS" /usr/bin/python3 -I "$WT/admin.py" allow-gate; echo rc=$?)"
echo "== 3. Класс: обычный профиль без окна «Разрешить» (как threads-mmixbiz у threads-leads), два прохода таймера"
C0=$(wc -l < $T/connects.log)
ENVS2=(--setenv=BU_NAME=${NAME}2 --setenv=BU_CDP_WS="$WS" --setenv=PATH="$T/bin:/usr/bin:/bin" --setenv=HOME="$HOME"
       --setenv=XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}")
for i in 7 8; do
  systemd-run --user --wait --quiet --collect -p Type=oneshot -p WorkingDirectory="$WT" "${ENVS2[@]}" \
    /bin/sh -c "echo 'print(\"PAGE\", page_info().get(\"url\"))' | $PY -c \"import sys; sys.path.insert(0, '$WT'); import run; run.main()\" >> $T/out.log 2>&1; echo \$? >> $T/rc.log"
  echo "проход $i rc=$(tail -1 $T/rc.log) daemon_pid=$(cat /tmp/bu-${NAME}2.pid 2>/dev/null || echo -)"
done
echo "   новых подключений за 2 прохода: $(( $(wc -l < $T/connects.log) - C0 )) (1 = демон пережил таймер)"
[[ -f /tmp/bu-${NAME}2.pid ]] && kill "$(cat /tmp/bu-${NAME}2.pid)" 2>/dev/null; sleep 0.5; rm -f /tmp/bu-${NAME}2.{sock,pid}
echo "== журнал демона /tmp/bu-$NAME.log"; sed 's/^/   /' /tmp/bu-$NAME.log
echo "== incidents.log"; sed 's/^/   /' $T/incidents.log
echo "== connects.log"; sed 's/^/   /' $T/connects.log
echo "== вывод проходов"; grep -v '^\s*$' $T/out.log | cut -c1-200 | sed 's/^/   /'
