#!/usr/bin/env bash
# Проверка 29.11 (инцидент bh-lease-idle-hold-1129): аренда Chrome владельца снимается через 10 мин простоя,
# даже когда все вызовы отбиваются кодом 75 на воротах раньше lease.py acquire (как ночью 29.11 при окне «Разрешить»).
# Старый код (OLD_REV) и новый (рабочая папка) идут рядом через настоящую обёртку owner-wrapper.sh, у каждого свой HOME.
# Подставной держатель берёт аренду и уходит; дальше раз в минуту вызов «как таймер». Ворота «Разрешить» берут
# живой /tmp/bu-default.pid только на чтение; запуск скрипта подменён заглушкой (.venv/bin/browser-harness), поэтому
# Chrome владельца не трогается, даже если «Разрешить» нажмут посреди проверки. Инциденты подменены записью в файл.
# Запуск: bash tests/lease_idle_sweep_e2e.sh [OLD_REV=2f811ea] [папка]  (идёт ~13 мин)
set -uo pipefail
WT="$(cd "$(dirname "$0")/.." && pwd)"
OLD_REV="${1:-2f811ea}"
T="${2:-$(mktemp -d)}"; mkdir -p "$T"
IDLE="${BH_LEASE_IDLE:-600}"
mk() {  # mk <имя> <rev|WORKTREE>
  local d="$T/$1/code"; mkdir -p "$d/.venv/bin" "$T/$1/home"
  if [[ "$2" == WORKTREE ]]; then cp "$WT"/*.py "$WT"/owner-wrapper.sh "$d/"
  else (cd "$WT" && git archive "$2" -- '*.py' owner-wrapper.sh) | tar -x -C "$d"; fi
  printf '#!/bin/sh\necho STUB-RUN; exit 0\n' > "$d/.venv/bin/browser-harness"
  printf '#!/bin/sh\necho "$(date +%%T) $*" >> %s/incidents.log\n' "$T/$1" > "$T/$1/incident"
  chmod +x "$d/.venv/bin/browser-harness" "$T/$1/incident"
}
mk old "$OLD_REV"; mk new WORKTREE
call() {  # один вызов «как таймер»: без агентских переменных, без терминала
  local who=$1 rc
  setsid env -i PATH=/usr/bin:/bin BROWSER_HARNESS_HOME="$T/$who/home" BH_DIR="$T/$who/code" BU_LOCK_WAIT=1 \
    BH_INCIDENT="$T/$who/incident" BH_LEASE_IDLE="$IDLE" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}" \
    bash "$T/$who/code/owner-wrapper.sh" <<<'print(1)' >>"$T/$who/out.log" 2>&1; rc=$?
  echo "$rc"
}
held() {  # кто в аренде по файлу состояния
  /usr/bin/python3 -c 'import json,sys
try: l=json.load(open(sys.argv[1])).get("lease")
except Exception: l=None
print(l["name"] if l else "свободно")' "$T/$1/home/.local/state/browser-harness/lease-default.json"
}
for who in old new; do   # подставной держатель: берёт аренду своим процессом и заканчивает вызов
  sleep 300 & SP=$!
  env -i PATH=/usr/bin:/bin HOME="$T/$who/home" BU_AGENT=fake-holder BH_LEASE_IDLE="$IDLE" \
    /usr/bin/python3 -I "$T/$who/code/lease.py" acquire --pid $SP
  kill $SP; wait $SP 2>/dev/null
  env -i PATH=/usr/bin:/bin HOME="$T/$who/home" BU_AGENT=fake-holder BH_LEASE_IDLE="$IDLE" \
    /usr/bin/python3 -I "$T/$who/code/lease.py" done --pid $SP
done
T0=$(date +%s)
echo "держатель fake-holder взял аренду и закончил вызов в $(date +%T); срок простоя $IDLE с → снятие около $(date -d @$((T0+IDLE)) +%T)"
printf '%-9s %-8s %-6s %-14s %-6s %s\n' время "+мин" "rc ст" "аренда ст" "rc нов" "аренда нов"
STEP="${STEP:-60}"; N=$(( (IDLE + ${TAIL_S:-150}) / STEP ))
for i in $(seq 1 $N); do
  sleep $(( T0 + i*STEP - $(date +%s) ))
  ro=$(call old); rn=$(call new)
  printf '%-9s %-8s %-6s %-14s %-6s %s\n' "$(date +%T)" "+$(( ($(date +%s)-T0)/60 ))" "$ro" "$(held old)" "$rn" "$(held new)"
done
for who in old new; do echo "== журнал аренды ($who)"; sed 's/^/   /' "$T/$who/home/.local/state/browser-harness/lease.log" | cut -c1-220; done
echo "== что ответили ворота (новый, последний вызов)"; tail -3 "$T/new/out.log" | cut -c1-220 | sed 's/^/   /'
echo "== заглушка запуска срабатывала (0 = до Chrome не дошли): старый $(grep -c STUB-RUN "$T/old/out.log"), новый $(grep -c STUB-RUN "$T/new/out.log")"
echo "== подставные инциденты: старый $(cat "$T/old/incidents.log" 2>/dev/null | wc -l), новый $(cat "$T/new/incidents.log" 2>/dev/null | wc -l)"
