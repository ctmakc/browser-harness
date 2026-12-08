// Проверка человеческого ввода в Playwright MCP (08.12): свежий процесс MCP на агентском Chrome :9333,
// обычные инструменты без флагов — browser_click, browser_type, browser_mouse_click_xy, browser_evaluate.
// Запуск: PW_HUMAN_TEST_HOSTS=127.0.0.1 node tests/pw_mcp_e2e.js [URL]
"use strict";
const { spawn } = require("child_process");
const URL = process.argv[2] || "http://127.0.0.1:18765/human_page.html";
const CLI = process.env.PW_MCP_CLI || `${process.env.HOME}/.local/share/playwright-mcp/node_modules/@playwright/mcp/cli.js`;
// PW_MCP_WRAPPER=~/.local/bin/playwright-mcp-agent — запуск через боевую обёртку (как у агентов, с их HOME)
const p = process.env.PW_MCP_WRAPPER
  ? spawn(process.env.PW_MCP_WRAPPER, ["--caps", "vision"], { stdio: ["pipe", "pipe", "inherit"], env: process.env })
  : spawn("node", [CLI, "--cdp-endpoint", "http://127.0.0.1:9333", "--caps", "vision"], { stdio: ["pipe", "pipe", "inherit"], env: process.env });
let buf = "", id = 0; const waiting = new Map();
p.stdout.on("data", (d) => { if (process.env.DBG) process.stderr.write("<< " + String(d).slice(0, 150) + "\n");
  buf += d; let i;
  while ((i = buf.indexOf("\n")) >= 0) {
    const line = buf.slice(0, i); buf = buf.slice(i + 1);
    try { const m = JSON.parse(line); if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); } } catch {}
  }
});
const rpc = (method, params) => new Promise((res) => { const n = ++id; waiting.set(n, res); p.stdin.write(JSON.stringify({ jsonrpc: "2.0", id: n, method, params }) + "\n"); });
const call = async (name, args) => { const r = await rpc("tools/call", { name, arguments: args }); return (r.result?.content || []).map((c) => c.text || "").join("\n") + (r.error ? "ERR " + JSON.stringify(r.error) : ""); };
const ref = (snap, label) => { const m = snap.match(new RegExp(label + "[^\\n]*\\[ref=([^\\]]+)\\]")); return m && m[1]; };
(async () => {
  await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "human-e2e", version: "1" } });
  p.stdin.write(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
  const t0 = Date.now();
  console.log((await call("browser_tabs", { action: "new" })).slice(0, 120));   // своя вкладка, чужие не трогаем
  let snap = await call("browser_navigate", { url: URL });
  if (!ref(snap, "Первая кнопка")) snap = await call("browser_snapshot", {});
  const r1 = ref(snap, "button \"Первая кнопка\""), r2 = ref(snap, "button \"Вторая кнопка\""), rn = ref(snap, "textbox \"имя\""), rf = ref(snap, "button \"Далёкая кнопка\"");
  console.log("refs", r1, r2, rn, rf);
  console.log((await call("browser_click", { element: "Первая кнопка", target: r1, ref: r1 })).slice(0, 200));
  console.log((await call("browser_type", { element: "имя", target: rn, ref: rn, text: "Hello human check 123" })).slice(0, 200));
  console.log((await call("browser_click", { element: "Далёкая кнопка", target: rf, ref: rf })).slice(0, 200));
  console.log((await call("browser_mouse_click_xy", { x: 300, y: 200 })).slice(0, 200));
  const rc = await call("browser_run_code_unsafe", { code: "async (page) => { await page.locator('#b2').click(); await page.fill('#msg', 'run code text'); return typeof human; }" });
  console.log("run_code:", (rc.match(/### Result\n([^\n]*)/) || [, rc.slice(0, 200)])[1]);
  const ev = await call("browser_evaluate", { function: "() => document.getElementById('b2').click()" });   // JS-клик → курсором
  console.log("evaluate .click():", ev.includes("Error") ? ev.slice(0, 200) : "прошёл");
  const mm = async () => JSON.parse((await call("browser_evaluate", { function: "() => JSON.stringify(window.__stats().mousemove)" })).match(/### Result\n"?(\d+)/)[1]);
  const m0 = await mm();
  await call("browser_wait_for", { time: 4 });                                                              // ожидание → мышь шевелится
  console.log("mousemove_during_wait4s", (await mm()) - m0);
  const st = await call("browser_evaluate", { function: "() => JSON.stringify(window.__stats())" });
  const m = st.match(/\{\\?"mousemove[\s\S]*?\}(?=\"|\n|$)/);
  console.log("RESULT", (m ? m[0] : st).replace(/\\"/g, '"'), "seconds", ((Date.now() - t0) / 1000).toFixed(1));
  console.log((await call("browser_tabs", { action: "close" })).slice(0, 80));
  p.kill();
  process.exit(0);
})().catch((e) => { console.error(e); p.kill(); process.exit(1); });
