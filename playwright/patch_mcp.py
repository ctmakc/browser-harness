#!/usr/bin/env python3
"""Вшить человеческий ввод (pw_human.js) в Playwright MCP агентского Chrome :9333 (закон владельца 08.12.2026).

Две вставки в playwright-core/lib/coreBundle.js:
  1) конструктор вкладки MCP (Tab) зовёт pw_human.install(page) — подмена click/fill/type/mouse на весь процесс;
  2) browser_run_code_unsafe получает объект `human` (human.scroll, human.wait, human.raw('причина', fn) …);
  3) browser_wait_for {time} ждёт с шевелением мыши (waitAlive).
Повторный запуск ничего не меняет (метка PW_HUMAN_PATCH). Перед первой правкой — бэкап coreBundle.js.bak-1208-human.
Запуск: python3 patch_mcp.py [каталог playwright-mcp]   (по умолчанию ~/.local/share/playwright-mcp)
Обёртка ~/.local/bin/playwright-mcp-agent зовёт его на каждом старте: после обновления пакета вставка вернётся.
"""
import os, shutil, sys
from pathlib import Path

# 08.12: обёртку запускают учётки Claude со своим HOME (~/.claude1-home …) — Path.home() вёл не туда, инцидент
# pw-human-patch был ложным. Каталог Playwright MCP один на машину: /home/llm (BH_HOME — для другой машины).
BASE = Path(os.environ.get("BH_HOME", "/home/llm"))
ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else BASE / ".local/share/playwright-mcp")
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


WAIT_OLD = "          await new Promise((f) => setTimeout(f, Math.min(3e4, params2.time * 1e3)));\n"
WAIT_MARK = "/*PW_HUMAN_WAIT2*/"   # WAIT2: обработчик получает context, вкладка — context.currentTab()
WAIT_NEW = (f"          {WAIT_MARK}await (async () => {{ try {{ return await require({str(JS)!r}).waitAlive(context.currentTab().page, Math.min(3e4, params2.time * 1e3)); }} "
            "catch (e) { return new Promise((f) => setTimeout(f, Math.min(3e4, params2.time * 1e3))); } })();\n")


def main():
    s = BUNDLE.read_text()
    todo = []
    if MARK not in s:
        if TAB_OLD not in s or RUN_OLD not in s:
            print("pw_human: не нашёл места вставки — версия Playwright MCP сменилась, нужен разбор", file=sys.stderr)
            return 3
        todo += [(TAB_OLD, TAB_NEW), (RUN_OLD, RUN_NEW)]
    old1 = s[s.find("/*PW_HUMAN_WAIT*/") - 10:].split("\n", 1)[0] if "/*PW_HUMAN_WAIT*/" in s else ""
    if old1:                    # первая версия вставки 08.12 (tab2 вне области видимости) — вернуть исходную строку
        line = next(l for l in s.split("\n") if "/*PW_HUMAN_WAIT*/" in l)
        s = s.replace(line + "\n", WAIT_OLD, 1)
    if WAIT_MARK not in s:      # browser_wait_for {time}: ждать с шевелением мыши (08.12, второе слово владельца)
        if WAIT_OLD in s:
            todo.append((WAIT_OLD, WAIT_NEW))
        else:
            print("pw_human: browser_wait_for не нашёл — ожидание по времени останется без шевеления", file=sys.stderr)
    if not todo:
        print("pw_human: вставка уже стоит")
        return 0
    bak = BUNDLE.with_name(BUNDLE.name + ".bak-1208-human")
    if not bak.exists():
        shutil.copy2(BUNDLE, bak)
    for old, new in todo:
        s = s.replace(old, new, 1)
    tmp = BUNDLE.with_suffix(".js.tmp")
    tmp.write_text(s)
    tmp.replace(BUNDLE)
    print(f"pw_human: вставок {len(todo)}, бэкап {bak}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
