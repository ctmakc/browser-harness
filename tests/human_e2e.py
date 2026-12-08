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
def box(sel):
    return js("(()=>{const r=document.querySelector(%s).getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()" % json.dumps(sel))
x, y = box("#b1"); click(x, y)                                   # сырой клик по точке
js("document.getElementById('b2').click()")                      # JS-клик
x, y = box("#name"); click(x, y); type_text("Hello human check 123")   # ввод целым текстом
x, y = box("#msg"); click(x, y); cdp("Input.insertText", text="raw insert text")  # сырой insertText
blocked = False
try:
    js("document.getElementById('b1').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
except Exception as e:
    blocked = "RawInputBlocked" in type(e).__name__ or "запрещено" in str(e)
with raw_input("проверка флага в тесте 08.12"):
    x, y = box("#b2"); click(x, y)                               # сырой клик с флагом — проходит, пишется в журнал
s = js("window.__stats()")
s["dispatchEvent_blocked"] = blocked
s["seconds"] = round(time.time() - t0, 1)
print("RESULT", json.dumps(s, ensure_ascii=False))
