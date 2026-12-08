#!/usr/bin/env bash
# Раскладка человеческого ввода по всем браузерам агентов (закон владельца 08.12.2026).
#   1) Playwright MCP :9333 — pw_human.js + human_sites.txt в ~/.local/share/playwright-mcp, вставка patch_mcp.py
#      (новые процессы MCP подхватывают сразу; обёртка playwright-mcp-agent перепатчивает на каждом старте);
#   2) claw (tanya-harness, brand-harness) — human.py, human_guard.py, human_sites.txt в ~/Developer/browser-harness,
#      подключение сторожа в helpers.py (один раз, бэкап helpers.py.bak-1208-human).
# Локальный browser-harness берёт файлы прямо из этого каталога — ему раскладка не нужна.
# Запуск: ./install-human.sh [--no-claw] [--no-pw]
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
CLAW="${TANYA_CLAW_HOST:-tanya@10.0.0.141}"
do_claw=1; do_pw=1
for a in "$@"; do case "$a" in --no-claw) do_claw=0 ;; --no-pw) do_pw=0 ;; esac; done

if [[ $do_pw == 1 ]]; then
  PW="$HOME/.local/share/playwright-mcp"
  [[ -f "$PW/pw_human.js" ]] && cp -p "$PW/pw_human.js" "$PW/pw_human.js.bak-$(date +%m%d-%H%M)"
  cp "$SRC/playwright/pw_human.js" "$SRC/human_sites.txt" "$PW/"
  /usr/bin/python3 -I "$SRC/playwright/patch_mcp.py" "$PW"
  node -e "require('$PW/pw_human.js')" && echo "playwright: pw_human.js на месте"
fi

if [[ $do_claw == 1 ]]; then
  R='~/Developer/browser-harness'
  ssh -o BatchMode=yes -o ConnectTimeout=8 "$CLAW" "cd $R && cp -p human.py human.py.bak-\$(date +%m%d-%H%M) 2>/dev/null; [ -f helpers.py.bak-1208-human ] || cp -p helpers.py helpers.py.bak-1208-human"
  scp -q -o BatchMode=yes "$SRC/human.py" "$SRC/human_guard.py" "$SRC/human_sites.txt" "$CLAW:Developer/browser-harness/"
  ssh -o BatchMode=yes "$CLAW" "cd $R && /usr/bin/python3 -I -" <<'PY'
from pathlib import Path
p = Path("helpers.py"); s = p.read_text()
MARK = "human_guard.install("
if MARK in s:
    print("claw: сторож уже подключён")
else:
    s = s.rstrip("\n") + '''


# --- человеческий ввод по умолчанию (08.12.2026, закон владельца; копия с машины владельца, install-human.sh) ---
# click/type_text/press_key/scroll идут через human.py; на площадках из human_sites.txt сырой клик, insertText и
# js(".click()") и синтетический MouseEvent тоже приходят на страницу курсором; wait/human_pause/wait_for_load
# шевелят мышью. Сырой ввод — `with raw_input("причина"):` (журнал ~/.local/state/browser-harness/human.log).
try:
    import human as _human_mod, human_guard as _human_guard
    _human_guard.install(_sys_h.modules[__name__], _human_mod)
    from human_guard import raw_input, RawInputBlocked  # noqa: F401
except Exception as _e_g:
    print("helpers: human_guard не подключился:", _e_g)
'''
    p.write_text(s)
    print("claw: сторож подключён")
import ast; ast.parse(p.read_text()); print("claw: helpers.py разбирается")
PY
fi
