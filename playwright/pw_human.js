// Человеческий ввод в Playwright MCP (агентский Chrome :9333). Закон владельца 08.12.2026: «вот там есть у нас
// скилл, который Playwright, он должен получить этот блок по антиботу … иногда просто всё по старинке, клики
// по точкам … нам подсносят мои профили».
//
// install(page) подменяет методы Playwright один раз на весь процесс MCP, поэтому обычные browser_click,
// browser_type, browser_fill_form, browser_hover, browser_mouse_click_xy и код в browser_run_code_unsafe
// (locator.click(), page.fill(), page.mouse.click() …) сами идут по-человечески:
//   курсор по кривой Безье от прошлой точки с разгоном/торможением и иногда перелётом; пауза 0,4–2 с перед
//   кликом; кнопка зажата 60–170 мс; точка — случайная внутри элемента; элемент вне экрана — докрутка колесом;
//   ввод по буквам 70–230 мс с паузами «подумать»; текст длиннее PW_PASTE_OVER (400) — пауза и вставка целиком.
// Ожидания живые: goto, waitForLoadState, waitForTimeout, locator.waitFor и browser_wait_for — пока ждём, мышь
// шевелится «от нетерпения» (подёргивания, курсор на соседние ссылки и кнопки без клика, изредка прокрутка).
// На площадках из human_sites.txt (общий список с browser-harness) JS-клики в page.evaluate / locator.evaluate /
// browser_evaluate (`.click()`, dispatchEvent(new MouseEvent('click'))) прокликиваются курсором по тем же элементам;
// keyboard.insertText коротким текстом набирается по буквам.
// Сырой ввод — только `await human.raw('причина', async () => { … })` в browser_run_code_unsafe или
// маркер /*raw-ok: причина*/ в коде evaluate; каждый случай — строка в журнале.
// Журнал: ~/.local/state/browser-harness/human.log (тот же, что у харнесса), имя профиля pw9333.
// PW_HUMAN=off — выключить подмену (только для отладки), PW_HUMAN_TEST_HOSTS=хост,хост — тестовые хосты.
"use strict";
const fs = require("fs");
const os = require("os");
const path = require("path");

// HOME у учёток Claude свой (~/.claude1-home …) — журнал и список держим в доме /home/llm, один на машину
const BASE = process.env.BH_HOME || "/home/llm";
// один список на всё: файл харнесса; копия рядом — запасная (install-human.sh кладёт её туда)
const SITES_FILE = process.env.PW_HUMAN_SITES ||
  [path.join(BASE, "Developer/browser-harness/human_sites.txt"), path.join(__dirname, "human_sites.txt")].find((f) => fs.existsSync(f)) ||
  path.join(__dirname, "human_sites.txt");
const LOG_FILE = path.join(BASE, ".local/state/browser-harness/human.log");
const PASTE_OVER = Number(process.env.PW_PASTE_OVER || 400);
const OFF = /^(off|0|no)$/i.test(process.env.PW_HUMAN || "");
const NAME = process.env.PW_HUMAN_NAME || "pw9333";
// 13.12, владелец: «затупы мышкой, движения, чехарда мышкой, клики не по центру кнопок и тп!!!!» — те же живые
// действия, что в human.py: промах мимо кнопки и поправка, крюк в сторону, заминка с микродрожью, клик не в центр,
// опечатки с Backspace, чтение ленты и перечитывание перед «Опубликовать». Вероятности — из окружения (тесты ставят 1).
const pf = (n, d) => { const v = Number(process.env[n]); return Number.isFinite(v) && process.env[n] !== undefined && process.env[n] !== "" ? Math.max(0, Math.min(1, v)) : d; };
const LIVE = {
  miss: pf("PW_HUMAN_MISS_P", 0.1), detour: pf("PW_HUMAN_DETOUR_P", 0.12), typo: pf("PW_HUMAN_TYPO_P", 0.012),
  distract: pf("PW_HUMAN_DISTRACT_P", 0.04), read: !/^(0|off|no)$/i.test(process.env.PW_HUMAN_READ || ""),
};
const PUBLISH_RE = /^\s*(post|post now|publish|share|share now|send|tweet|reply|comment|submit|upload|schedule|done|опубликовать|публикация|поделиться|отправить|разместить|запланировать|ответить|комментировать|опублікувати|надіслати|поділитися|відповісти)\s*$/i;

let SITES = null;
function sites() {
  if (SITES) return SITES;
  SITES = new Set();
  try {
    for (let l of fs.readFileSync(SITES_FILE, "utf8").split("\n")) {
      l = l.split("#")[0].trim().toLowerCase();
      if (l) SITES.add(l);
    }
  } catch (e) { /* нет файла — сторож только для тестовых хостов */ }
  for (const h of (process.env.PW_HUMAN_TEST_HOSTS || "").split(",")) if (h.trim()) SITES.add(h.trim().toLowerCase());
  return SITES;
}
function hostOf(page) {
  try { return new URL(page.url()).hostname.toLowerCase(); } catch { return ""; }
}
function guarded(host) {
  for (const s of sites()) if (host === s || host.endsWith("." + s)) return true;
  return false;
}
function jlog(page, event, detail = "") {
  try {
    fs.mkdirSync(path.dirname(LOG_FILE), { recursive: true });
    const ts = new Date();
    const p = (n) => String(n).padStart(2, "0");
    const stamp = `${ts.getFullYear()}-${p(ts.getMonth() + 1)}-${p(ts.getDate())} ${p(ts.getHours())}:${p(ts.getMinutes())}:${p(ts.getSeconds())}`;
    fs.appendFileSync(LOG_FILE, `${stamp}\tpw-mcp-${process.pid}\t${NAME}\t${page ? hostOf(page) : ""}\t${event}\t${String(detail).replace(/\s+/g, " ").slice(0, 200)}\n`);
  } catch { /* журнал не должен ронять клик */ }
}

const rnd = (a, b) => a + Math.random() * (b - a);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function gauss() { let u = 0, v = 0; while (!u) u = Math.random(); while (!v) v = Math.random(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }
function lognorm(mean, sd) { return Math.exp(Math.log(mean) + sd * gauss()); }

const ORIG = {};
const pos = new WeakMap();   // page → [x, y]
let depth = 0;               // >0 — наш собственный вызов, подмену не применять
let rawWhy = null;

async function inner(fn) { depth++; try { return await fn(); } finally { depth--; } }

async function viewport(page) {
  const v = page.viewportSize();
  if (v) return v;
  try { return await ORIG.pageEvaluate.call(page, () => ({ width: innerWidth, height: innerHeight })); } catch { return { width: 1280, height: 800 }; }
}

function bezier([x0, y0], [x3, y3], n) {
  const dist = Math.hypot(x3 - x0, y3 - y0) || 1;
  const bend = dist * rnd(0.08, 0.35) * (Math.random() < 0.5 ? -1 : 1);
  const nx = -(y3 - y0) / dist, ny = (x3 - x0) / dist;
  const a = rnd(0.2, 0.4), b = rnd(0.6, 0.85);
  const p1 = [x0 + (x3 - x0) * a + nx * bend, y0 + (y3 - y0) * a + ny * bend];
  const k = rnd(0.3, 1.0);
  const p2 = [x0 + (x3 - x0) * b + nx * bend * k, y0 + (y3 - y0) * b + ny * bend * k];
  const pts = [];
  for (let i = 1; i <= n; i++) {
    const u = i / n;
    let t = u * u * (3 - 2 * u);
    t = Math.min(1, Math.max(0, t + rnd(-0.012, 0.012) * (1 - Math.abs(2 * u - 1))));
    const mt = 1 - t;
    const x = mt ** 3 * x0 + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * x3;
    const y = mt ** 3 * y0 + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * y3;
    pts.push([x + rnd(-0.6, 0.6), y + rnd(-0.6, 0.6)]);
  }
  pts[pts.length - 1] = [x3, y3];
  return pts;
}

async function moveTo(page, x, y) {
  const mouse = page.mouse;
  let p0 = pos.get(page);
  if (!p0) { const v = await viewport(page); p0 = [rnd(v.width * 0.3, v.width * 0.7), rnd(v.height * 0.3, v.height * 0.7)]; }
  const dist = Math.hypot(x - p0[0], y - p0[1]);
  const t0 = Date.now();
  if (dist >= 2) {
    const dur = (rnd(0.25, 0.45) + dist / rnd(900, 1700)) * 1000;
    const over = dist > 250 && Math.random() < 0.35;
    let tx = x, ty = y;
    if (over) { const ang = Math.atan2(y - p0[1], x - p0[0]); const o = rnd(8, 28); tx = x + Math.cos(ang) * o + rnd(-6, 6); ty = y + Math.sin(ang) * o + rnd(-6, 6); }
    const n = Math.max(8, Math.floor(dur / 1000 * rnd(55, 75)));
    let due = Date.now();
    for (const [px, py] of bezier(p0, [tx, ty], n)) {
      await ORIG.mouseMove.call(mouse, px, py);
      due += dur / n * rnd(0.6, 1.4);
      const w = due - Date.now(); if (w > 0) await sleep(w);
    }
    if (over) {
      await sleep(rnd(80, 250));
      for (const [px, py] of bezier([tx, ty], [x, y], 6 + Math.floor(Math.random() * 7))) { await ORIG.mouseMove.call(mouse, px, py); await sleep(rnd(12, 30)); }
    }
  } else {
    await ORIG.mouseMove.call(mouse, x, y);
  }
  pos.set(page, [x, y]);
  return Date.now() - t0;
}

async function wheel(page, dy) {
  let left = Math.abs(dy); const sign = dy > 0 ? 1 : -1;
  while (left > 1) {
    const step = Math.min(left, [100, 100, 120, 80, 150][Math.floor(Math.random() * 5)] * rnd(0.8, 1.2));
    await ORIG.mouseWheel.call(page.mouse, 0, sign * step);
    left -= step;
    await sleep(Math.random() < 0.8 ? rnd(50, 200) : rnd(300, 700));
  }
  await sleep(rnd(250, 600));
}

function pickPoint(b) {
  const cx = b.x + b.width / 2, cy = b.y + b.height / 2;
  const x = cx + Math.max(-b.width * 0.35, Math.min(b.width * 0.35, gauss() * b.width / 7));
  const y = cy + Math.max(-b.height * 0.3, Math.min(b.height * 0.3, gauss() * b.height / 7));
  return [x, y];
}

// у человека свой «прицел» на весь процесс: чуть в сторону и ниже центра, плюс разброс; ровно в центр — никогда
const AIM = [gauss() * 0.1, 0.06 + gauss() * 0.08];
function aimPoint(b) {
  const w = Math.max(1, b.width), h = Math.max(1, b.height);
  const cx = b.x + w / 2, cy = b.y + h / 2;
  let dx = 0, dy = 0;
  for (let i = 0; i < 12; i++) {
    dx = Math.max(-w * 0.38, Math.min(w * 0.38, (AIM[0] + gauss() * 0.15) * w));
    dy = Math.max(-h * 0.32, Math.min(h * 0.32, (AIM[1] + gauss() * 0.13) * h));
    if (Math.abs(dx) >= Math.max(1.5, w * 0.05) || Math.abs(dy) >= Math.max(1.5, h * 0.08)) break;
  }
  return [cx + dx, cy + dy];
}
function missPoint(b, from, v) {
  const cx = b.x + b.width / 2, cy = b.y + b.height / 2;
  const ang = Math.atan2(cy - from[1], cx - from[0]);
  const far = Math.random() < 0.65, gap = rnd(4, 16);
  let x, y, where;
  if (Math.abs(Math.cos(ang)) * b.height >= Math.abs(Math.sin(ang)) * b.width) {
    const side = (Math.cos(ang) > 0 ? 1 : -1) * (far ? 1 : -1);
    x = cx + side * (b.width / 2 + gap); y = cy + rnd(-b.height * 0.4, b.height * 0.4); where = side > 0 ? "правее" : "левее";
  } else {
    const side = (Math.sin(ang) > 0 ? 1 : -1) * (far ? 1 : -1);
    y = cy + side * (b.height / 2 + gap); x = cx + rnd(-b.width * 0.4, b.width * 0.4); where = side > 0 ? "ниже" : "выше";
  }
  return [Math.min(v.width - 2, Math.max(2, x)), Math.min(v.height - 2, Math.max(2, y)), gap, where];
}
// заминка над кнопкой с микродрожью руки, в конце — точно в точку клика
async function dwell(page, x, y, lo = 300, hi = 1500) {
  const d = rnd(lo, hi), end = Date.now() + d; let n = 0;
  while (Date.now() < end - 100) {
    await sleep(Math.max(0, Math.min(rnd(70, 300), end - Date.now() - 50)));
    if (Math.random() < 0.6 && Date.now() < end - 60) { await ORIG.mouseMove.call(page.mouse, x + rnd(-1.6, 1.6), y + rnd(-1.6, 1.6)); n++; }
  }
  await ORIG.mouseMove.call(page.mouse, x, y); pos.set(page, [x, y]);
  const w = end - Date.now(); if (w > 0) await sleep(w);
  jlog(page, "dwell", `заминка перед кликом ${(d / 1000).toFixed(2)} с, наведение с микродрожью ${n} раз`);
}
async function detour(page, x, y) {
  const v = await viewport(page);
  const p0 = pos.get(page) || [v.width / 2, v.height / 2];
  const dist = Math.hypot(x - p0[0], y - p0[1]) || 1, t = rnd(0.25, 0.7), side = (Math.random() < 0.5 ? -1 : 1) * rnd(80, 260);
  const mx = Math.min(v.width - 10, Math.max(10, p0[0] + (x - p0[0]) * t - (y - p0[1]) / dist * side));
  const my = Math.min(v.height - 10, Math.max(10, p0[1] + (y - p0[1]) * t + (x - p0[0]) / dist * side));
  await moveTo(page, mx, my); await sleep(rnd(150, 700));
  jlog(page, "detour", `лишнее движение: крюк в сторону через ${Math.round(mx)},${Math.round(my)} (${Math.round(Math.abs(side))} px от прямой)`);
}
// перечитать набранное: курсор по строкам, без прокрутки
async function glance(page, ms) {
  const end = Date.now() + ms, v = await viewport(page); let n = 0;
  const [x0, y0] = pos.get(page) || [v.width / 2, v.height / 2];
  while (Date.now() < end - 400) {
    const lx = Math.min(v.width - 10, Math.max(10, x0 - rnd(60, 260))), ly = Math.min(v.height - 10, Math.max(10, y0 - rnd(30, 160) + n * rnd(10, 24)));
    await moveTo(page, lx, ly); await moveTo(page, Math.min(v.width - 10, lx + rnd(120, 360)), ly + rnd(-4, 4)); n++;
    await sleep(Math.max(0, Math.min(rnd(200, 800), end - Date.now() - 300)));
  }
  const w = end - Date.now(); if (w > 0) await sleep(w);
  jlog(page, "glance", `перечитываю перед публикацией ${(ms / 1000).toFixed(1)} с: курсор прошёл по ${n} строкам`);
}
// чтение ленты: колесо порциями, между ними «читает», изредка чуть вверх; back — вернуться к исходной прокрутке
async function readFeed(page, ms, back = true, why = "читаю ленту") {
  const vis = await ORIG.pageEvaluate.call(page, () => document.visibilityState).catch(() => "visible");
  if (vis !== "visible") { await sleep(ms); return 0; }
  const room = await ORIG.pageEvaluate.call(page, () => Math.max(0, (document.scrollingElement || document.documentElement).scrollHeight - innerHeight - scrollY)).catch(() => 0);
  if (room < 120) { await fidget(page, ms, why + " (прокручивать нечего)"); return 0; }
  const end = Date.now() + ms, v = await viewport(page);
  const y0 = await ORIG.pageEvaluate.call(page, () => scrollY).catch(() => 0);
  let downs = 0, ups = 0;
  const p = pos.get(page);
  if (!p || p[0] <= 0 || p[1] <= 0 || p[0] >= v.width || p[1] >= v.height) await moveTo(page, rnd(v.width * 0.35, v.width * 0.65), rnd(v.height * 0.35, v.height * 0.6));
  while (Date.now() < end - 1200) {
    if (downs && Math.random() < 0.18) { await wheel(page, -rnd(80, 220)); ups++; } else { await wheel(page, rnd(180, 520)); downs++; }
    const tEnd = Date.now() + Math.min(rnd(800, 3000), Math.max(0, end - Date.now() - 1000));
    while (Date.now() < tEnd - 300) {
      const [x, y] = pos.get(page) || [v.width / 2, v.height / 2];
      await moveTo(page, Math.min(v.width - 10, Math.max(10, x + rnd(-160, 200))), Math.min(v.height - 10, Math.max(10, y + rnd(-60, 90))));
      await sleep(Math.max(0, Math.min(rnd(200, 900), tEnd - Date.now())));
    }
    const w = tEnd - Date.now(); if (w > 0) await sleep(w);
  }
  let moved = (await ORIG.pageEvaluate.call(page, () => scrollY).catch(() => y0)) - y0;
  if (back && Math.abs(moved) > 1) {
    await sleep(rnd(300, 800));
    for (let i = 0; i < 4 && Math.abs(moved) > 2; i++) { await wheel(page, -moved); moved = (await ORIG.pageEvaluate.call(page, () => scrollY).catch(() => y0)) - y0; }
  }
  const w = end - Date.now(); if (w > 0) await sleep(w);
  jlog(page, "read", `${why} ${(ms / 1000).toFixed(1)} с: прокруток вниз ${downs}, вверх ${ups}${back ? ", вернулся к началу" : ""}`);
  return downs + ups;
}
const readDone = new Set();
async function readOnArrival(page, lo = 2500, hi = 6000, p = 0.7) {
  if (!LIVE.read || !guarded(hostOf(page))) return false;
  let key = ""; try { const u = new URL(page.url()); key = u.origin + u.pathname.replace(/\/$/, ""); } catch { return false; }
  if (readDone.has(key)) return false;
  readDone.add(key);
  if (Math.random() >= p) return false;
  await readFeed(page, rnd(lo, hi), true, "зашёл на страницу: читаю ленту перед действиями");
  return true;
}
// подход курсора к элементу: иногда крюк, иногда промах и поправка; meta — подпись кнопки и «пункт меню»
async function approach(page, b, x, y, meta) {
  const v = await viewport(page);
  const p0 = pos.get(page) || [v.width / 2, v.height / 2];
  if (!meta.menu && Math.random() < LIVE.detour && Math.hypot(x - p0[0], y - p0[1]) > 120) await detour(page, x, y);
  else if (!meta.menu && Math.random() < 0.08) { await moveTo(page, rnd(v.width * 0.15, v.width * 0.85), rnd(v.height * 0.15, v.height * 0.85)); await sleep(rnd(200, 900)); }
  if (b && !meta.menu && Math.random() < LIVE.miss) {
    const [mx, my, gap, where] = missPoint(b, pos.get(page) || p0, v);
    await moveTo(page, mx, my); await sleep(rnd(150, 550));
    const ms = await moveTo(page, x, y);
    jlog(page, "miss", `промах мимо кнопки «${(meta.text || "").slice(0, 24)}»: встал на ${Math.round(gap)} px ${where} края → поправка в ${Math.round(x)},${Math.round(y)}`);
    return ms;
  }
  return moveTo(page, x, y);
}
const META_FN = (e) => {
  const c = e.closest ? e : e.parentElement;
  return { text: ((c.innerText || c.value || c.getAttribute("aria-label") || "") + "").trim().split("\n")[0].slice(0, 40),
    menu: !!c.closest("[role=menu],[role=listbox],[role=menuitem],[role=option],[role=combobox]") };
};
async function meta(loc) {
  try { return typeof loc.locator === "function" && typeof loc.page === "function" && !loc.asElement ? await ORIG.locEvaluate.call(loc, META_FN) : await loc.evaluate(META_FN); }
  catch { return { text: "", menu: false }; }
}
async function afterPublish(page) {
  try { await sleep(rnd(1000, 2200)); await readFeed(page, rnd(3000, 7000), true, "после публикации смотрю ленту"); } catch { /* страница ушла */ }
}

async function boxInView(loc, timeout, page) {
  page = page || loc.page();
  let b = await loc.boundingBox({ timeout: timeout || 15000 });
  const v = await viewport(page);
  for (let i = 0; b && i < 12 && (b.y + b.height < 60 || b.y > v.height - 60); i++) {
    // курсор к середине и колесом к элементу, как человек
    const p = pos.get(page);
    if (!p || p[0] <= 0 || p[1] <= 0 || p[0] >= v.width || p[1] >= v.height) await moveTo(page, rnd(v.width * 0.35, v.width * 0.65), rnd(v.height * 0.35, v.height * 0.6));
    await wheel(page, b.y - v.height * rnd(0.35, 0.55));
    b = await loc.boundingBox();
  }
  return b;
}

async function ready(loc, timeout) {
  const t = timeout || 15000;
  await loc.waitFor({ state: "visible", timeout: t });
  const end = Date.now() + t;
  while (!(await loc.isEnabled().catch(() => true)) && Date.now() < end) await sleep(200);
}

async function hits(loc, x, y) {
  try {
    return await ORIG.locEvaluate.call(loc, (e, [x, y]) => { const h = document.elementFromPoint(x, y); return !!h && (h === e || e.contains(h) || h.contains(e)); }, [x, y]);
  } catch { return true; }
}

async function front(page) {
  // в скрытой вкладке Chrome не рисует кадры: проверки Playwright и ввод мыши там висят — вкладку вперёд
  try {
    if ((await ORIG.pageEvaluate.call(page, () => document.visibilityState)) !== "visible") {
      await page.bringToFront(); await sleep(rnd(300, 700)); jlog(page, "front", "вкладка выведена вперёд");
    }
  } catch { /* страница без JS (pdf и т.п.) */ }
}

async function humanClick(loc, options = {}, clickCount = 1) {
  const page = loc.page();
  await front(page);
  if (Math.random() < LIVE.distract) await fidget(page, rnd(2000, 5000), "отвлёкся перед действием");
  // готовность элемента: видим и включён. Пробный клик Playwright (trial) не годится: в этой сборке
  // через CDP он кликает по-настоящему (проверено 08.12 — двойные клики)
  await ready(loc, options.timeout);
  const b = await boxInView(loc, options.timeout);
  if (!b) throw new Error("human click: элемент без размеров");
  let [x, y] = aimPoint(b);
  for (let i = 0; i < 3 && !(await hits(loc, x, y)); i++) {   // точка перекрыта (оверлей, липкая шапка) — другая точка
    await sleep(rnd(150, 400));
    const b2 = await loc.boundingBox(); if (b2) [x, y] = aimPoint(b2);
  }
  const m = await meta(loc);
  const ms = await approach(page, b, x, y, m);
  const publish = LIVE.read && PUBLISH_RE.test(m.text || "");
  if (publish) { await glance(page, rnd(1200, 3500)); await moveTo(page, x, y); }
  await dwell(page, x, y);
  const mods = options.modifiers || [];
  for (const m of mods) await page.keyboard.down(m === "ControlOrMeta" ? (process.platform === "darwin" ? "Meta" : "Control") : m);
  for (let i = 1; i <= clickCount; i++) {
    await ORIG.mouseDown.call(page.mouse, { button: options.button || "left", clickCount: i });
    await sleep(rnd(60, 170));
    await ORIG.mouseUp.call(page.mouse, { button: options.button || "left", clickCount: i });
    if (i < clickCount) await sleep(rnd(90, 160));
  }
  for (const m of mods.reverse()) await page.keyboard.up(m === "ControlOrMeta" ? (process.platform === "darwin" ? "Meta" : "Control") : m);
  jlog(page, "click", `«${(m.text || "").slice(0, 24)}» в ${Math.round(x)},${Math.round(y)} (от центра ${Math.round(x - b.x - b.width / 2)},${Math.round(y - b.y - b.height / 2)} px при кнопке ${Math.round(b.width)}×${Math.round(b.height)}), курсор ${ms} мс`);
  if (publish) await afterPublish(page);
}

async function typeChars(page, text) {
  const kb = page.keyboard;
  if (text.length > PASTE_OVER) {
    await sleep(rnd(600, 1600));
    await ORIG.kbInsert.call(kb, text);
    await sleep(rnd(400, 1000));
    jlog(page, "paste", `${text.length} симв целиком`);
    return;
  }
  const base = rnd(110, 190);
  const t0 = Date.now(); let thinks = 0, fixes = 0, bs = 0;
  const allow = LIVE.typo > 0 && await typoOk(page, text);
  let word = lognorm(1, 0.22);
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    let wrong;
    if (allow && i > 2 && /\p{L}/u.test(ch) && Math.random() < LIVE.typo && (wrong = neighbor(ch))) {
      await ORIG.kbType.call(kb, wrong);
      let extra = 0; const want = [0, 0, 1, 1, 2][Math.floor(Math.random() * 5)];
      while (extra < want && i + 1 + extra < text.length && /\p{L}/u.test(text[i + 1 + extra])) { await sleep(lognorm(base, 0.35)); await ORIG.kbType.call(kb, text[i + 1 + extra]); extra++; }
      await sleep(rnd(250, 900));                                  // заметил
      for (let k = 0; k <= extra; k++) { await ORIG.kbPress.call(kb, "Backspace"); bs++; await sleep(rnd(70, 160)); }
      await sleep(rnd(100, 350)); fixes++;
      jlog(page, "typo", `опечатка: «${wrong}» вместо «${ch}»${extra ? ` и ещё ${extra} букв(ы)` : ""} → Backspace ×${extra + 1}, исправил`);
    }
    await ORIG.kbType.call(kb, ch);
    if (ch === " " || ch === "\n") word = lognorm(1, 0.22);
    let d = lognorm(base * word, 0.4);
    if (" .,!?\n".includes(ch)) d += rnd(30, 180);
    if (Math.random() < 0.025 && i > 3) { d += rnd(500, 1800); thinks++; }
    await sleep(Math.min(d, 2500));
  }
  jlog(page, "type", `${text.length} симв за ${((Date.now() - t0) / 1000).toFixed(1)} с, пауз ${thinks}, опечаток ${fixes}${fixes ? ` (исправлены, Backspace ×${bs})` : ""}`);
}
const ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm", "йцукенгшщзхъ", "фывапролджэ", "ячсмитьбю"];
function neighbor(ch) {
  const lo = ch.toLowerCase();
  for (let ri = 0; ri < ROWS.length; ri++) {
    const i = ROWS[ri].indexOf(lo); if (i < 0) continue;
    const opts = [i - 1, i + 1].filter((j) => j >= 0 && j < ROWS[ri].length).map((j) => ROWS[ri][j]);
    const other = ri % 3 < 2 ? ri + 1 : ri - 1;
    if (i < ROWS[other].length && Math.random() < 0.3) opts.push(ROWS[other][i]);
    const n = opts[Math.floor(Math.random() * opts.length)];
    return ch === lo ? n : n.toUpperCase();
  }
  return null;
}
// опечатки — только в обычном тексте; адреса, ссылки, логины, коды, пароли — без ошибок
async function typoOk(page, text) {
  if (text.length < 8 || !/\s/.test(text.trim()) || /https?:\/\/|www\.|\S@\S|[\\=<>{}]|^\S*[/:]\S*$/.test(text)) return false;
  try {
    return !(await ORIG.pageEvaluate.call(page, () => { const e = document.activeElement; return !!e && (e.type === "password" || e.type === "email" || e.type === "url" ||
      /pass|mail|url|code|otp|login|user/i.test((e.name || "") + (e.id || "") + (e.autocomplete || ""))); }));
  } catch { return true; }
}

async function editable(loc) {
  try {
    return await ORIG.locEvaluate.call(loc, (e) => e.isContentEditable || e.tagName === "TEXTAREA" ||
      (e.tagName === "INPUT" && ["text", "search", "email", "url", "tel", "password", "number", ""].includes((e.getAttribute("type") || "").toLowerCase())));
  } catch { return false; }
}

async function humanFill(loc, value, options = {}) {
  const page = loc.page();
  if (!(await editable(loc))) return ORIG.locFill.call(loc, value, options);
  await humanClick(loc, options);
  await sleep(rnd(250, 700));
  await page.keyboard.press("ControlOrMeta+a");
  await sleep(rnd(150, 400));
  await page.keyboard.press("Backspace");
  await sleep(rnd(200, 600));
  if (value) await typeChars(page, value);
}

function skip(page) { return OFF || depth > 0 || rawWhy; }
function rawNote(page, what) { if (rawWhy) jlog(page, "raw-" + what, `флаг: ${rawWhy}`); }

const CLICK_RE = /\.click\s*\(\s*\)/;
const DISPATCH_RE = /dispatchEvent\s*\(\s*new\s+(Mouse|Pointer)Event\s*\(\s*['"`](click|mousedown|mouseup|pointerdown|pointerup)/;
// JS-клик на площадке из списка (el.click(), dispatchEvent(new MouseEvent('click'))) — элементы перехватываются
// в странице и прокликиваются курсором; невидимый элемент (скрытая ссылка скачивания) — обычным JS-кликом с записью.
function wantsConvert(page, fn, arg) {
  if (OFF || depth > 0) return false;
  const code = (typeof fn === "function" ? fn.toString() : String(fn)) + " " + (typeof arg === "string" ? arg : "");
  if (!CLICK_RE.test(code) && !DISPATCH_RE.test(code)) return false;
  if (!guarded(hostOf(page))) return false;
  const m = code.match(/\/\*\s*raw-ok:\s*([^*]{3,})\*\//);
  if (rawWhy || m) { jlog(page, "raw-js", `флаг: ${rawWhy || m[1].trim()}`); return false; }
  return true;
}
const CAPTURE_ON = () => {
  const W = window;
  if (!W.__bhOrigClick) W.__bhOrigClick = HTMLElement.prototype.click;
  if (!W.__bhOrigDispatch) W.__bhOrigDispatch = EventTarget.prototype.dispatchEvent;
  W.__bhClicks = [];
  const add = (e) => { if (W.__bhClicks[W.__bhClicks.length - 1] !== e) W.__bhClicks.push(e); };
  HTMLElement.prototype.click = function () { add(this); };
  EventTarget.prototype.dispatchEvent = function (ev) {
    if (this instanceof Element && ev instanceof MouseEvent && /^(click|dblclick|mousedown|mouseup|pointerdown|pointerup)$/.test(ev.type)) { add(this); return true; }
    return W.__bhOrigDispatch.call(this, ev);
  };
};
const CAPTURE_OFF = () => {
  const W = window;
  if (W.__bhOrigClick) HTMLElement.prototype.click = W.__bhOrigClick;
  if (W.__bhOrigDispatch) EventTarget.prototype.dispatchEvent = W.__bhOrigDispatch;
  return (W.__bhClicks || []).length;
};
async function convertEval(page, run) {
  return inner(async () => {
    await ORIG.pageEvaluate.call(page, CAPTURE_ON);
    let r, n = 0;
    try { r = await run(); } finally { n = await ORIG.pageEvaluate.call(page, CAPTURE_OFF).catch(() => 0); }
    for (let i = 0; i < n; i++) {
      const h = (await page.evaluateHandle((i) => window.__bhClicks[i], i)).asElement();
      const vis = h && await ORIG.pageEvaluate.call(page, (i) => { const e = window.__bhClicks[i]; return !!(e && e.isConnected && e.getClientRects().length); }, i);
      if (vis) {
        await front(page);
        const b = await boxInView(h, 15000, page);
        const [x, y] = aimPoint(b);
        const ms = await approach(page, b, x, y, await meta(h));
        await dwell(page, x, y);
        await ORIG.mouseDown.call(page.mouse, { button: "left", clickCount: 1 });
        await sleep(rnd(60, 170));
        await ORIG.mouseUp.call(page.mouse, { button: "left", clickCount: 1 });
        jlog(page, "js-click→cursor", `элемент ${i + 1}/${n} в ${Math.round(x)},${Math.round(y)}, курсор ${ms} мс`);
      } else {
        await ORIG.pageEvaluate.call(page, (i) => window.__bhOrigClick.call(window.__bhClicks[i]), i);
        jlog(page, "js-click-hidden", `элемент ${i + 1}/${n} невидим — JS-клик`);
      }
    }
    return r;
  });
}

// ---------- живое ожидание (владелец 08.12: «если он ждёт какой-то загрузки, то он может мышкой пошарудить
// немножко от нетерпения») ----------
const NEAR_FN = ([px, py]) => {
  const out = [];
  for (const e of document.querySelectorAll("a[href],button,[role=button],[role=tab],[role=link]")) {
    if (e.closest("[aria-haspopup],[role=menu]")) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 8 || r.height < 8 || r.bottom < 40 || r.top > innerHeight - 40 || r.right < 0 || r.left > innerWidth) continue;
    const d = Math.hypot(r.left + r.width / 2 - px, r.top + r.height / 2 - py);
    if (d > 40 && d < 380) out.push({ x: r.left, y: r.top, width: r.width, height: r.height });
    if (out.length > 40) break;
  }
  return out;
};
async function fidget(page, ms, why = "ожидание") {
  const end = Date.now() + ms;
  let n = 0;
  try {
    const vis = await ORIG.pageEvaluate.call(page, () => document.visibilityState).catch(() => "visible");
    if (vis !== "visible" || ms < 500) { const w = end - Date.now(); if (w > 0) await sleep(w); return 0; }
    const v = await viewport(page);
    var start = pos.get(page) ? [...pos.get(page)] : null;
    const stopAt = end - (start ? 900 : 250);      // запас на возврат курсора
    while (Date.now() < stopAt) {
      const r = Math.random();
      const p = pos.get(page) || [v.width / 2, v.height / 2];
      if (r < 0.45) {
        const a = rnd(0, 2 * Math.PI), d = rnd(5, 40);
        await moveTo(page, Math.min(v.width - 5, Math.max(5, p[0] + Math.cos(a) * d)), Math.min(v.height - 5, Math.max(5, p[1] + Math.sin(a) * d))); n++;
      } else if (r < 0.7) {
        const near = await ORIG.pageEvaluate.call(page, NEAR_FN, p).catch(() => []);
        if (near.length) { const [x, y] = pickPoint(near[Math.floor(Math.random() * near.length)]); await moveTo(page, x, y); n++; }
      } else if (r < 0.8 && Date.now() < end - 2000) {
        const y0 = await ORIG.pageEvaluate.call(page, () => scrollY).catch(() => 0);
        const d = rnd(40, 140) * (y0 < 150 ? 1 : (Math.random() < 0.5 ? -1 : 1));
        await wheel(page, d);
        const back = (await ORIG.pageEvaluate.call(page, () => scrollY).catch(() => y0)) - y0;
        if (Math.abs(back) > 1) { await sleep(rnd(300, 900)); await wheel(page, -back); }
        n++;
      }
      await sleep(Math.max(0, Math.min(end - Date.now(), rnd(300, 1400))));
    }
    // курсор вернуть туда, где он был: после паузы часто идёт mouse.down() в ту же точку
    if (n && start && (Math.abs((pos.get(page) || start)[0] - start[0]) > 2 || Math.abs((pos.get(page) || start)[1] - start[1]) > 2)) await moveTo(page, start[0], start[1]);
  } catch { /* страница ушла на загрузку — доживаем паузу */ }
  const w = end - Date.now(); if (w > 0) await sleep(w);
  if (n) jlog(page, "fidget", `${why} ${(ms / 1000).toFixed(1)} с: мышь шевелилась ${n} раз`);
  return n;
}
// шевелить мышью, пока идёт promise (загрузка, ожидание элемента)
async function whileWaiting(page, promise, why) {
  let done = false;
  const p = Promise.resolve(promise).finally(() => { done = true; });
  const loop = inner(async () => { await sleep(rnd(300, 800)); while (!done) await fidget(page, rnd(700, 1500), why); });
  try { return await p; } finally { await loop.catch(() => {}); }
}
async function waitAlive(page, ms) { return inner(() => fidget(page, ms)); }

const AT_FN = ([x, y]) => {
  const e = document.elementFromPoint(x, y); if (!e) return null;
  const c = e.closest("button,a[href],[role=button],[role=link],[role=menuitem],[role=tab],[role=option],[role=checkbox],[role=radio],[role=switch],input,textarea,select,label,summary,[contenteditable=true],[tabindex]") || e;
  const r = c.getBoundingClientRect();
  if (r.width < 8 || r.height < 8 || r.width > 720 || r.height > 280 || x < r.left || x > r.right || y < r.top || y > r.bottom) return null;
  window.__bhAt = c;
  return { x: r.left, y: r.top, w: r.width, h: r.height, tag: c.tagName.toLowerCase(),
    t: ((c.innerText || c.value || c.getAttribute("aria-label") || "") + "").trim().split("\n")[0].slice(0, 40),
    m: !!c.closest("[role=menu],[role=listbox],[role=menuitem],[role=option],[role=combobox]") };
};
const HIT_FN = ([x, y]) => { const e = document.elementFromPoint(x, y); return !!(e && window.__bhAt && (window.__bhAt === e || window.__bhAt.contains(e))); };

const pageOf = new WeakMap();   // mouse/keyboard → page (у клиентских объектов Playwright ссылки на страницу нет)
function pg(obj) { return pageOf.get(obj) || obj._page || null; }

function install(page) {
  if (!page) return;
  pageOf.set(page.mouse, page); pageOf.set(page.keyboard, page);
  if (ORIG.done) return;
  const L = Object.getPrototypeOf(page.locator("body"));
  const P = Object.getPrototypeOf(page);
  const M = Object.getPrototypeOf(page.mouse);
  const K = Object.getPrototypeOf(page.keyboard);
  Object.assign(ORIG, {
    locClick: L.click, locDblclick: L.dblclick, locFill: L.fill, locType: L.type, locPressSeq: L.pressSequentially,
    locPress: L.press, locHover: L.hover, locCheck: L.check, locUncheck: L.uncheck, locSetChecked: L.setChecked,
    locSelect: L.selectOption, locEvaluate: L.evaluate, pageEvaluate: P.evaluate,
    mouseMove: M.move, mouseDown: M.down, mouseUp: M.up, mouseClick: M.click, mouseDblclick: M.dblclick, mouseWheel: M.wheel,
    kbType: K.type, kbInsert: K.insertText, kbPress: K.press,
  });
  L.click = async function (options = {}) {
    if (skip(this.page()) || options.trial) { rawNote(this.page(), "click"); return ORIG.locClick.call(this, options); }
    return inner(() => humanClick(this, options, options.clickCount || 1));
  };
  L.dblclick = async function (options = {}) {
    if (skip(this.page()) || options.trial) { rawNote(this.page(), "dblclick"); return ORIG.locDblclick.call(this, options); }
    return inner(() => humanClick(this, options, 2));
  };
  L.fill = async function (value, options = {}) {
    if (skip(this.page())) { rawNote(this.page(), "fill"); return ORIG.locFill.call(this, value, options); }
    return inner(() => humanFill(this, value, options));
  };
  const seq = (origName) => async function (text, options = {}) {
    if (skip(this.page()) || options.delay) return ORIG[origName].call(this, text, options);
    return inner(async () => { await humanClick(this, options); await sleep(rnd(200, 600)); await typeChars(this.page(), text); });
  };
  L.type = seq("locType");
  L.pressSequentially = seq("locPressSeq");
  L.press = async function (key, options = {}) {
    if (!skip(this.page())) await sleep(rnd(150, 600));
    return ORIG.locPress.call(this, key, options);
  };
  L.hover = async function (options = {}) {
    if (skip(this.page()) || options.trial) return ORIG.locHover.call(this, options);
    return inner(async () => {
      await front(this.page());
      await ready(this, options.timeout);
      const b = await boxInView(this, options.timeout);
      const [x, y] = pickPoint(b);
      await moveTo(this.page(), x, y);
      jlog(this.page(), "hover", `${Math.round(x)},${Math.round(y)}`);
    });
  };
  const checker = (want) => async function (options = {}) {
    if (skip(this.page()) || options.trial) return (want ? ORIG.locCheck : ORIG.locUncheck).call(this, options);
    return inner(async () => {
      if ((await this.isChecked()) !== want) await humanClick(this, options);
      if ((await this.isChecked()) !== want) await (want ? ORIG.locCheck : ORIG.locUncheck).call(this, options);
    });
  };
  L.check = checker(true);
  L.uncheck = checker(false);
  L.setChecked = async function (checked, options = {}) { return (checked ? L.check : L.uncheck).call(this, options); };
  L.selectOption = async function (values, options = {}) {
    if (!skip(this.page())) await inner(async () => { const b = await boxInView(this, options.timeout); if (b) { const [x, y] = pickPoint(b); await moveTo(this.page(), x, y); await sleep(rnd(300, 1200)); } });
    return ORIG.locSelect.call(this, values, options);
  };
  L.evaluate = async function (fn, arg, options) {
    if (wantsConvert(this.page(), fn, arg)) return convertEval(this.page(), () => ORIG.locEvaluate.call(this, fn, arg, options));
    return ORIG.locEvaluate.call(this, fn, arg, options);
  };
  P.evaluate = async function (fn, arg) {
    if (wantsConvert(this, fn, arg)) return convertEval(this, () => ORIG.pageEvaluate.call(this, fn, arg));
    return ORIG.pageEvaluate.call(this, fn, arg);
  };
  // ожидания: пока страница грузится или ждём элемент — мышь шевелится; после перехода — «осмотреться»
  const origGoto = P.goto, origWaitLoad = P.waitForLoadState, origWaitTimeout = P.waitForTimeout, origWaitFor = L.waitFor;
  P.goto = async function (url, options) {
    if (skip(this)) return origGoto.call(this, url, options);
    const r = await whileWaiting(this, origGoto.call(this, url, options), "грузится");
    await inner(async () => { if (!(await readOnArrival(this).catch(() => false))) await fidget(this, rnd(1200, 3500), "осматриваюсь после загрузки"); });
    return r;
  };
  if (origWaitLoad) P.waitForLoadState = async function (state, options) {
    if (skip(this)) return origWaitLoad.call(this, state, options);
    return whileWaiting(this, origWaitLoad.call(this, state, options), "грузится");
  };
  if (origWaitTimeout) P.waitForTimeout = async function (ms) {
    if (skip(this)) return origWaitTimeout.call(this, ms);
    return inner(() => fidget(this, ms));
  };
  L.waitFor = async function (options) {
    if (skip(this.page())) return origWaitFor.call(this, options);
    return whileWaiting(this.page(), origWaitFor.call(this, options), "жду элемент");
  };
  // page.click(selector) и т.п. → через локатор, чтобы получить человеческий путь
  for (const m of ["click", "dblclick", "fill", "type", "press", "hover", "check", "uncheck", "selectOption"]) {
    const o = P[m];
    if (typeof o !== "function") continue;
    P[m] = async function (selector, ...rest) {
      if (typeof selector !== "string" || skip(this)) return o.call(this, selector, ...rest);
      const loc = this.locator(selector);
      return loc[m](...rest);
    };
  }
  M.move = async function (x, y, options = {}) {
    const page = pg(this);
    if (!page || skip(page) || options.steps) return ORIG.mouseMove.call(this, x, y, options);
    return inner(() => moveTo(page, x, y));
  };
  M.click = async function (x, y, options = {}) {
    const page = pg(this);
    if (!page || skip(page)) { if (page) rawNote(page, "mouse.click"); return ORIG.mouseClick.call(this, x, y, options); }
    return inner(async () => {
      await front(page);
      // 13.12: точка скрипта — обычно ровно центр кнопки; кликаем в случайную точку внутри того же элемента
      const t = await ORIG.pageEvaluate.call(page, AT_FN, [x, y]).catch(() => null);
      let b = null, m = { text: "", menu: false };
      if (t) {
        b = { x: t.x, y: t.y, width: t.w, height: t.h }; m = { text: t.t, menu: t.m };
        for (let i = 0; i < 5; i++) {
          const [nx, ny] = aimPoint(b);
          if (await ORIG.pageEvaluate.call(page, HIT_FN, [nx, ny]).catch(() => false)) { jlog(page, "retarget", `точка скрипта ${Math.round(x)},${Math.round(y)} → ${Math.round(nx)},${Math.round(ny)} внутри <${t.tag}> «${(t.t || "").slice(0, 24)}»`); x = nx; y = ny; break; }
        }
      }
      const ms = await approach(page, b, x, y, m);
      const publish = LIVE.read && PUBLISH_RE.test(m.text || "");
      if (publish) { await glance(page, rnd(1200, 3500)); await moveTo(page, x, y); }
      await dwell(page, x, y);
      const n = options.clickCount || 1;
      for (let i = 1; i <= n; i++) {
        await ORIG.mouseDown.call(this, { button: options.button || "left", clickCount: i });
        await sleep(options.delay || rnd(60, 170));
        await ORIG.mouseUp.call(this, { button: options.button || "left", clickCount: i });
        if (i < n) await sleep(rnd(90, 160));
      }
      jlog(page, "mouse.click", `${Math.round(x)},${Math.round(y)}${b ? ` (от центра ${Math.round(x - b.x - b.width / 2)},${Math.round(y - b.y - b.height / 2)} px)` : ""} курсор ${ms} мс`);
      if (publish) await afterPublish(page);
    });
  };
  M.dblclick = async function (x, y, options = {}) { return M.click.call(this, x, y, { ...options, clickCount: 2 }); };
  K.type = async function (text, options = {}) {
    const page = pg(this);
    if (!page || skip(page) || options.delay) return ORIG.kbType.call(this, text, options);
    return inner(() => typeChars(page, text));
  };
  K.insertText = async function (text) {
    const page = pg(this);
    if (!page || skip(page) || !guarded(hostOf(page)) || text.length <= 1) return ORIG.kbInsert.call(this, text);
    return inner(() => typeChars(page, text));
  };
  K.press = async function (key, options = {}) {
    const page = pg(this);
    if (page && !skip(page)) await sleep(rnd(120, 500));
    return ORIG.kbPress.call(this, key, options);
  };
  ORIG.done = true;
  jlog(page, "install", "подмена ввода включена");
}

// Объект `human` в browser_run_code_unsafe
function api(page) {
  return {
    click: (target, o) => (typeof target === "string" ? page.locator(target) : target).click(o),
    type: (target, text) => (typeof target === "string" ? page.locator(target) : target).fill(text),
    move: (x, y) => inner(() => moveTo(page, x, y)),
    scroll: (dy) => inner(() => wheel(page, dy)),
    pause: (lo = 0.8, hi = 2.5) => sleep(rnd(lo * 1000, hi * 1000)),
    guarded: () => guarded(hostOf(page)),
    wait: (seconds = 1.5) => waitAlive(page, seconds * 1000),
    read: (seconds = 6, back = true) => inner(() => readFeed(page, seconds * 1000, back)),
    fidget: (seconds = 1.5) => waitAlive(page, seconds * 1000),
    raw: async (why, fn) => {
      if (!why || String(why).trim().length < 3) throw new Error("human.raw: нужна причина словами");
      jlog(page, "raw-on", why);
      const prev = rawWhy; rawWhy = String(why);
      try { return await fn(); } finally { rawWhy = prev; }
    },
  };
}

module.exports = { install, api, guarded, hostOf, waitAlive, LIVE };
