#!/usr/bin/env python3
"""Сторож Claude Code для Playwright MCP (закон владельца 08.12.2026: клики и ввод только по-человечески).

Человеческий ввод вшит в сам Playwright MCP (pw_human.js) — но процессы MCP, запущенные ДО вставки, кликают
по старинке. Этот PreToolUse-хук на mcp__playwright__* вводе:
  - находит процесс Playwright MCP своей сессии (ребёнок того же Claude Code) и сравнивает время его старта
    со временем вставки (coreBundle.js);
  - старый процесс + страница на площадке из human_sites.txt → вызов проходит, а агент получает инструкцию
    с готовым человеческим кликом и вводом для browser_run_code_unsafe (владелец 08.12: «мы стараемся работать
    не через запреты, а через инструкции»);
  - всё остальное пропускает молча (в новом процессе клики и так идут курсором).
Журнал — ~/.local/state/browser-harness/human.log. Любая ошибка хука = пропуск (не ломать работу).
"""
import json, os, re, sys, time
from pathlib import Path

HOME = Path(os.environ.get("BH_HOME", "/home/llm"))   # у учёток Claude HOME свой (~/.claude1-home)
BUNDLE = HOME / ".local/share/playwright-mcp/node_modules/playwright-core/lib/coreBundle.js"
SITES = [HOME / "Developer/browser-harness/human_sites.txt", HOME / ".local/share/playwright-mcp/human_sites.txt"]
LOG = HOME / ".local/state/browser-harness/human.log"
INPUT_TOOLS = re.compile(r"^mcp__playwright__browser_(click|type|fill_form|hover|mouse_click_xy|mouse_down|mouse_up|"
                         r"mouse_move_xy|mouse_drag_xy|press_key|press_sequentially|select_option|drag|evaluate|run_code_unsafe)$")


def sites():
    for f in SITES:
        if f.exists():
            return {l.split("#")[0].strip().lower() for l in f.read_text().splitlines() if l.split("#")[0].strip()}
    return set()


def guarded(host, ss):
    host = (host or "").lower()
    return any(host == s or host.endswith("." + s) for s in ss)


def ppid(pid):
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
    except Exception:
        return 0


def start_epoch(pid):
    try:
        ticks = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = next(float(l.split()[1]) for l in open("/proc/stat") if l.startswith("btime"))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except Exception:
        return None


def mcp_procs_of_session():
    """Процессы Playwright MCP — дети ближайшего предка хука (Claude Code)."""
    anc, p = [], os.getppid()
    for _ in range(5):
        if p <= 1:
            break
        anc.append(p); p = ppid(p)
    kids = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")
        except Exception:
            continue
        if "playwright" in cmd and ("mcp/cli.js" in cmd or "playwright-mcp-agent" in cmd or "@playwright/mcp" in cmd):
            kids.setdefault(ppid(int(d.name)), []).append(int(d.name))
    for a in anc:
        if a in kids:
            return kids[a]
    return []


def current_host(transcript):
    """Хост текущей вкладки из последнего ответа Playwright MCP в журнале сессии."""
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, 2); size = fh.tell(); fh.seek(max(0, size - 400_000))
            tail = fh.read().decode(errors="ignore")
    except Exception:
        return ""
    urls = re.findall(r"\(current\) \[[^\]]*\]\((https?://[^)\s\\]+)", tail) + re.findall(r"Page URL: (https?://[^\s\\\"]+)", tail)
    if not urls:
        return ""
    # последнее упоминание по позиции
    best = max(urls, key=lambda u: tail.rfind(u))
    m = re.match(r"https?://([^/:?#]+)", best)
    return m.group(1) if m else ""


def log(host, event, detail):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as fh:
            fh.write(f"{time.strftime('%F %T')}\thook-{os.environ.get('CLAUDE_CODE_SESSION_ID', '?')[:12]}\tpw9333\t{host}\t{event}\t{detail[:200]}\n")
    except OSError:
        pass


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    tool = data.get("tool_name", "")
    if not INPUT_TOOLS.match(tool):
        return 0
    try:
        # время первой вставки — когда снят бэкап чистого coreBundle; вставки нет вовсе — все процессы старые
        bak = BUNDLE.with_name(BUNDLE.name + ".bak-1208-human")
        patched_at = bak.stat().st_ctime if (bak.exists() and b"PW_HUMAN_PATCH" in BUNDLE.read_bytes()) else float("inf")
    except Exception:
        return 0
    procs = mcp_procs_of_session()
    starts = [s for s in (start_epoch(p) for p in procs) if s]
    if not starts or min(starts) >= patched_at:
        return 0          # свежий процесс с человеческим вводом (или MCP не наш) — пропуск
    host = current_host(data.get("transcript_path", ""))
    if not guarded(host, sites()):
        return 0
    log(host, "hint old-mcp", tool)
    hint = (f"{host} — площадка с аккаунтом, а Playwright MCP этой сессии запущен до 08.12 17:05 и кликает по точке. "
            "Кликни и напечатай по-человечески через browser_run_code_unsafe, например:\n"
            "async (page) => {\n"
            "  const el = page.getByRole('button', { name: 'Далее' });            // нужный элемент\n"
            "  const b = await el.boundingBox(); const x = b.x + b.width * (0.3 + Math.random() * 0.4), y = b.y + b.height * (0.35 + Math.random() * 0.3);\n"
            "  await page.mouse.move(x - 120 - Math.random() * 200, y + 60 - Math.random() * 120, { steps: 8 });\n"
            "  await page.mouse.move(x, y, { steps: 25 + Math.floor(Math.random() * 15) });   // путь к кнопке\n"
            "  await page.waitForTimeout(400 + Math.random() * 1500);              // подумать перед кликом\n"
            "  await page.mouse.down(); await page.waitForTimeout(60 + Math.random() * 110); await page.mouse.up();\n"
            "  // ввод: await page.keyboard.type('текст', { delay: 120 + Math.random() * 80 });\n"
            "}\n"
            "Либо продолжай в новой сессии (там browser_click сам идёт курсором) или в tanya-harness (click/type_text там человеческие).")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": hint}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
