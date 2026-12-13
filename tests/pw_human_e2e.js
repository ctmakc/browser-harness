// Проверка живости pw_human.js без процесса MCP (13.12, владелец: «затупы мышкой, чехарда мышкой, клики не по центру
// кнопок и тп!!!!»): Playwright подключается к любому Chrome по CDP, подмена ставится напрямую, редкие действия
// включены на каждый шаг. Проверка по странице (isTrusted, смещение клика от центра, Backspace, колесо) и по журналу.
// Запуск: PW_HUMAN_TEST_HOSTS=127.0.0.1 PW_HUMAN_MISS_P=1 PW_HUMAN_DETOUR_P=1 PW_HUMAN_TYPO_P=0.09 \
//         node tests/pw_human_e2e.js <cdp http://127.0.0.1:PORT> [URL]
"use strict";
const fs = require("fs");
const path = require("path");
const { chromium } = require(process.env.PW_CORE || "/home/llm/.local/share/playwright-mcp/node_modules/playwright-core");
const H = require(path.join(__dirname, "..", "playwright", "pw_human.js"));
const CDP = process.argv[2] || "http://127.0.0.1:9555";
const URL = process.argv[3] || "http://127.0.0.1:18765/human_page.html";
const LOG = path.join(process.env.BH_HOME || "/home/llm", ".local/state/browser-harness/human.log");

(async () => {
  const log0 = fs.existsSync(LOG) ? fs.statSync(LOG).size : 0;
  const t0 = Date.now();
  const browser = await chromium.connectOverCDP(CDP);
  const ctx = browser.contexts()[0] || await browser.newContext();
  const page = await ctx.newPage();
  H.install(page);
  const human = H.api(page);
  await page.goto(URL);                                                    // чтение ленты при заходе (площадка из списка)
  const center = async (sel) => page.evaluate((s) => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }, sel);
  await page.locator("#b1").click();                                       // промах, крюк, заминка, не в центр
  const [x, y] = await center("#b2"); await page.mouse.click(x, y);       // центр от скрипта → сдвиг внутри кнопки
  const TXT = "Привет, это проверка живого набора и some english words for typos";
  await page.locator("#msg").fill(TXT);                                    // опечатки с Backspace
  const y0 = await page.evaluate(() => scrollY);
  await human.read(6);                                                     // чтение ленты с возвратом
  const y1 = await page.evaluate(() => scrollY);
  H.LIVE.miss = 0; H.LIVE.detour = 0;
  await page.locator("#pub").click();                                      // «Опубликовать»: перечитать до, лента после
  const s = await page.evaluate(() => window.__stats());
  const lines = fs.readFileSync(LOG).subarray(log0).toString().split("\n").filter((l) => l.includes(`pw-mcp-${process.pid}`));
  const has = (w) => { const l = lines.find((l) => l.includes(w)); return l ? l.split("\t").slice(-2).join(" ").slice(0, 150) : null; };
  const offs = s.offsets.filter((o) => !String(o[0]).endsWith("(JS)"));
  const checks = {
    "клик не в центр (страница)": offs.length >= 3 && offs.every((o) => Math.abs(o[1]) + Math.abs(o[2]) >= 1),
    "точка скрипта сдвинута в кнопке (журнал)": has("точка скрипта"),
    "заминка перед кликом (журнал)": has("наведение с микродрожью"),
    "промах с поправкой (журнал)": has("промах мимо кнопки"),
    "лишнее движение (журнал)": has("крюк в сторону"),
    "опечатка исправлена (журнал)": has("опечатка:"),
    "Backspace дошёл до страницы": s.backspace > 0,
    "текст в поле верный после опечаток": s.msg_text === TXT,
    "чтение ленты (журнал)": has("читаю ленту"),
    "прокрутка колесом была": s.wheel > 0,
    "после чтения вернулся": Math.abs(y1 - y0) <= 3,
    "перечитал перед публикацией (журнал)": has("перечитываю перед публикацией"),
    "после публикации смотрел ленту (журнал)": has("после публикации"),
    "недоверенных событий 0": s.untrusted === 0,
  };
  for (const [k, v] of Object.entries(checks)) console.log("CHECK", v ? "ok  " : "FAIL", k, "|", typeof v === "string" ? v : "");
  console.log("OFFSETS", JSON.stringify(offs));
  const failed = Object.entries(checks).filter(([, v]) => !v).map(([k]) => k);
  console.log("RESULT2", JSON.stringify({ ok: !failed.length, failed, backspace: s.backspace, wheel: s.wheel, mousemove: s.mousemove, seconds: ((Date.now() - t0) / 1000).toFixed(1) }));
  await page.close();
  await browser.close().catch(() => {});
  process.exit(failed.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
