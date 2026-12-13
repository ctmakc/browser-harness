# Проверка человеческого ввода по умолчанию (08.12). Скрипт пишется «по старинке», как агенты до правки:
# click(x, y), js("...click()"), type_text(), cdp("Input.insertText") — без флагов и без human_*.
# Запуск: BH_HUMAN_TEST_HOSTS=127.0.0.1 <харнесс> < tests/human_e2e.py  (TEST_URL — адрес страницы human_page.html)
import json, os, time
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
