#!/usr/bin/env python3
"""Вшить человеческий ввод (pw_human.js) в Playwright MCP агентского Chrome :9333 (закон владельца 08.12.2026).

Две вставки в playwright-core/lib/coreBundle.js:
  1) конструктор вкладки MCP (Tab) зовёт pw_human.install(page) — подмена click/fill/type/mouse на весь процесс;
  2) browser_run_code_unsafe получает объект `human` (human.scroll, human.raw('причина', fn) …).
Повторный запуск ничего не меняет (метка PW_HUMAN_PATCH). Перед первой правкой — бэкап coreBundle.js.bak-1208-human.
Запуск: python3 patch_mcp.py [каталог playwright-mcp]   (по умолчанию ~/.local/share/playwright-mcp)
Обёртка ~/.local/bin/playwright-mcp-agent зовёт его на каждом старте: после обновления пакета вставка вернётся.
"""
import shutil, sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / ".local/share/playwright-mcp")
BUNDLE = ROOT / "node_modules/playwright-core/lib/coreBundle.js"
JS = ROOT / "pw_human.js"
MARK = "/*PW_HUMAN_PATCH*/"

TAB_OLD = "        this.context = context;\n        this.page = page;\n        this._onPageClose = onPageClose;\n"
TAB_NEW = (TAB_OLD +
           f"        {MARK}try {{ require({str(JS)!r}).install(page); }} catch (e) {{ console.error(\"pw_human:\", e && e.message); }}\n")
RUN_OLD = "        const context = {\n          page: tab2.page,\n          __end__\n        };\n"
RUN_NEW = ("        const context = {\n          page: tab2.page,\n"
           f"          {MARK}human: (() => {{ try {{ return require({str(JS)!r}).api(tab2.page); }} catch (e) {{ return void 0; }} }})(),\n"
           "          __end__\n        };\n")


def main():
    s = BUNDLE.read_text()
    if MARK in s:
        print("pw_human: вставка уже стоит")
        return 0
    if TAB_OLD not in s or RUN_OLD not in s:
        print("pw_human: не нашёл места вставки — версия Playwright MCP сменилась, нужен разбор", file=sys.stderr)
        return 3
    bak = BUNDLE.with_name(BUNDLE.name + ".bak-1208-human")
    if not bak.exists():
        shutil.copy2(BUNDLE, bak)
    s = s.replace(TAB_OLD, TAB_NEW, 1).replace(RUN_OLD, RUN_NEW, 1)
    tmp = BUNDLE.with_suffix(".js.tmp")
    tmp.write_text(s)
    tmp.replace(BUNDLE)
    print(f"pw_human: вставка сделана, бэкап {bak}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
