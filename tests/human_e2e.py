# Проверка человеческого ввода по умолчанию (08.12). Скрипт пишется «по старинке», как агенты до правки:
# click(x, y), js("...click()"), type_text(), cdp("Input.insertText") — без флагов и без human_*.
# Запуск: BH_HUMAN_TEST_HOSTS=127.0.0.1 <харнесс> < tests/human_e2e.py  (TEST_URL — адрес страницы human_page.html)
# 13.12 (владелец: «затупы мышкой, чехарда мышкой, клики не по центру кнопок»): вторая часть включает редкие
# действия на каждый шаг и проверяет по странице и по журналу human.log: клик не в центр, заминку с микродрожью,
# промах с поправкой, крюк в сторону, опечатки с Backspace, чтение ленты, перечитывание перед «Опубликовать».
import json, os, time
from pathlib import Path
_LOGF = Path(os.environ.get("BH_HOME", str(Path.home()))) / ".local/state/browser-harness/human.log"
_log0 = _LOGF.stat().st_size if _LOGF.exists() else 0
URL = os.environ.get("TEST_URL", "http://127.0.0.1:18765/human_page.html")
t0 = time.time()
try:  # тестовый хост в список площадок и там, куда окружение не доходит (claw по ssh)
    import human_guard; human_guard.SITES.add("127.0.0.1")
except Exception as e:
    print("human_guard нет:", e)
open_url(URL, reload=True) if "open_url" in globals() else goto(URL)
wait_for_load()
if not js("!!document.querySelector('#b1')"):
    # браузер за прокси (Chrome Тани) не видит локальный адрес — та же разметка на внешней странице example.com
    import re
    html = next(open(f).read() for f in ("/tmp/humantest/human_page.html", "/home/llm/Developer/browser-harness/tests/human_page.html") if os.path.exists(f))
    open_url("https://example.com/", reload=True); wait_for_load()
    human_guard.SITES.add("example.com")
    body = re.search(r"<body>(.*?)<script>", html, re.S).group(1)
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    js("(()=>{document.head.insertAdjacentHTML('beforeend','<style>'+%s+'</style>');document.body.innerHTML=%s;return 1})()" % (json.dumps(style), json.dumps(body)))
    js(script.replace("const S=", "window.S=").replace("window.__stats=", "window.__stats=") + ";1")
    print("страница: example.com с проверочной разметкой")
def box(sel):
    return js("(()=>{const r=document.querySelector(%s).getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()" % json.dumps(sel))
x, y = box("#b1"); click(x, y)                                   # сырой клик по точке
js("document.getElementById('b2').click()")                      # JS-клик
x, y = box("#name"); click(x, y); type_text("Hello human check 123")   # ввод целым текстом
x, y = box("#msg"); click(x, y); cdp("Input.insertText", text="raw insert text")  # сырой insertText
before = len(js("window.__stats()")["clicks"])
js("document.getElementById('b1').dispatchEvent(new MouseEvent('click',{bubbles:true}))")   # синтетический клик
s1 = js("window.__stats()")
dispatch_ok = len(s1["clicks"]) == before + 1 and s1["clicks"][-1] == "b1" and s1["untrusted"] == 0
mm0 = s1["mousemove"]
wait(4)                                                          # обычное ожидание — мышь должна шевелиться
mm_wait = js("window.__stats()")["mousemove"] - mm0
with raw_input("проверка флага в тесте 08.12"):
    x, y = box("#b2"); click(x, y)                               # сырой клик с флагом — проходит, пишется в журнал
s = js("window.__stats()")
s["dispatchEvent_to_cursor"] = dispatch_ok
s["mousemove_during_wait4s"] = mm_wait
s["seconds"] = round(time.time() - t0, 1)
print("RESULT", json.dumps(s, ensure_ascii=False))

# ---------- 13.12: живость ----------
import human
human._MISS_P, human._DETOUR_P, human._TYPO_P = 1.0, 1.0, 0.09     # каждое редкое действие — на каждом шаге
n0 = len(js("window.__stats()")["clicks"])
human_click("#b1")                                                # промах + крюк + заминка + клик не в центр
x, y = box("#b2"); click(x, y)                                    # точка ровно в центре от скрипта → сдвиг внутри кнопки
TXT = "Привет, это проверка живого набора и some english words for typos"
human_fill("#msg", TXT)                                           # опечатки с исправлением Backspace
y_before = js("scrollY")
human_read(6)                                                     # чтение ленты с возвратом
y_after = js("scrollY")
human._MISS_P, human._DETOUR_P = 0.0, 0.0
human_click("#pub")                                               # «Опубликовать»: перечитать до, смотреть ленту после
s2 = js("window.__stats()")
lines = [l.split("\t")[-1].strip() for l in _LOGF.read_bytes()[_log0:].decode(errors="replace").splitlines() if "\thlog\t" in l]
def has(word, lines=lines):
    hit = [l for l in lines if word in l]
    return hit[0][:150] if hit else None
offs = [o for o in s2["offsets"][n0:] if not o[0].endswith("(JS)")]
checks = {
    "клик не в центр (страница)": all(abs(o[1]) + abs(o[2]) >= 1 for o in offs) and len(offs) >= 3,
    "точка скрипта сдвинута в кнопке (журнал)": has("точка скрипта"),
    "заминка перед кликом (журнал)": has("наведение с микродрожью"),
    "промах с поправкой (журнал)": has("промах мимо кнопки"),
    "лишнее движение (журнал)": has("крюк в сторону"),
    "опечатка исправлена (журнал)": has("опечатка:"),
    "Backspace дошёл до страницы": s2["backspace"] > 0,
    "текст в поле верный после опечаток": s2["msg_text"] == TXT,
    "чтение ленты (журнал)": has("читаю ленту"),
    "прокрутка колесом была": s2["wheel"] > s["wheel"] if "wheel" in s else s2["wheel"] > 0,
    "после чтения вернулся": abs((y_after or 0) - (y_before or 0)) <= 3,
    "перечитал перед публикацией (журнал)": has("перечитываю перед публикацией"),
    "после публикации смотрел ленту (журнал)": has("после публикации"),
    "недоверенных событий 0": s2["untrusted"] == 0,
}
for k, v in checks.items():
    print("CHECK", "ok  " if v else "FAIL", k, "|", v if isinstance(v, str) else "")
print("OFFSETS", offs)
print("RESULT2", json.dumps({"ok": all(bool(v) for v in checks.values()), "failed": [k for k, v in checks.items() if not v],
      "backspace": s2["backspace"], "wheel": s2["wheel"], "seconds": round(time.time() - t0, 1)}, ensure_ascii=False))
