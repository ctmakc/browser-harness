import sys

from admin import (
    AllowPending,
    ensure_daemon,
    note_allow_pending,
    list_cloud_profiles,
    list_local_profiles,
    restart_daemon,
    start_remote_daemon,
    stop_remote_daemon,
    sync_local_profile,
)
from helpers import *

HELP = """Browser Harness

Read SKILL.md for the default workflow and examples.

Typical usage:
  uv run bh <<'PY'
  ensure_real_tab()
  print(page_info())
  PY

Helpers are pre-imported. The daemon auto-starts and connects to the running browser.
"""


def main():
    if len(sys.argv) > 1 and sys.argv[1] in {"-h", "--help"}:
        print(HELP)
        return
    if sys.stdin.isatty():
        sys.exit(
            "browser-harness reads Python from stdin. Use:\n"
            "  browser-harness <<'PY'\n"
            "  print(page_info())\n"
            "  PY"
        )
    sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.abspath(__file__)))
    import nightgate
    nightgate.check()  # 18.11: Chrome владельца днём закрыт для кронов (07:00–23:00), код 75
    try:
        ensure_daemon()
    except AllowPending as e:
        # 29.11: Chrome владельца ждёт «Разрешить» — код 75 (кроны и таймеры пропускают проход тихо),
        # одна запись в инциденты на ночь вместо сбоя rc=1 и инцидента от каждого таймера.
        print(f"browser-harness: {e}", file=sys.stderr)
        import re
        m = re.search(r"pid (\d+)", str(e))
        note_allow_pending(None, int(m.group(1)) if m else None)
        sys.exit(75)
    exec(sys.stdin.read())


if __name__ == "__main__":
    main()
