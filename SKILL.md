---
name: browser-harness
description: Direct browser control via CDP. Use when the user wants to automate, scrape, test, or interact with web pages. Connects to the user's already-running Chrome.
---

# browser-harness

> **Пароли из Chrome подставляй сам (закон владельца 13.11.2026, для всех агентов).** Форма просит пароль владельца (вход, «подтвердите паролем», Confirm) и он сохранён в Chrome → `fill_saved_password('<css поля>')` (несколько логинов у сайта — `pick=2…`). Это настоящий клик + подсказка Chrome + системные клавиши (XTest): пароль ложится в поле, агент его текста не видит. Вернуло True → жми кнопку сам. False (пароль не сохранён, фокус ушёл) → только тогда просить владельца. Менеджер паролей Chrome для скриптов по-прежнему закрыт (аудит 05.11), value поля не читать и не печатать. Только Chrome владельца на этой машине.

> **Chrome владельца закрыт для агентов (22.09.2026).** Анкеты, формы, регистрации, заявки, любые сайты без его личного логина → `tanya-harness <<'PY' ... PY` (те же helpers, Chrome Тани на claw). `browser-harness` из агентской сессии без `BH_OWNER_WHY="…"` отвечает кодом 64. Причину ставить только когда нужен именно залогиненный кабинет владельца; каждый такой запуск пишется в `~/.local/state/browser-harness/owner-chrome.log`.
>
> **Куда идти вместо Chrome владельца (08.12.2026, владелец: «есть браузер Тани, есть один компьютер у нас удалённый, второй компьютер удалённый»).** Пока владелец трогает мышь или клавиатуру (10 мин), его Chrome закрыт всем кодом 75 (`nightgate.owner_present`). С 09.12 так же закрыт, пока он на встрече: в pipewire (`pw-dump`) камера или микрофон в состоянии running отданы браузеру или звонилке либо захват микрофона идёт (`/proc/asound/card*/pcm*c/sub*/status` = RUNNING); причина «на встрече (камера/микрофон: …)». Что `/dev/video0` открыт самим pipewire, встречей не считается (fuser видит только его, а не того, кто взял камеру); наш записыватель MeetMind без браузера тоже. Выключатель `BH_OWNER_MEETING=0` — только для отладки; в очереди не больше 2 ждущих агентов, третий получает 75 (`BH_LEASE_QUEUE_CAP`). Рабочие места агентов, все проверены 08.12 22:19:
> - браузер с входом Тани, формы, регистрации, FB/IG, кабинеты, где Таня — второй пользователь → `tanya-harness <<'PY' … PY` (claw, ssh `openclaw-lan`);
> - тесты, сборки, публичный сбор, тяжёлый счёт без секретов → `hm-run <папка> "<команда>"` (Hostman `ssh hm-batch`, 8 ядер/16 ГБ, до ~27.12) или `aws-run <папка> "<команда>"` (AWS Канада `ssh aws-batch`, 4 ядра/16 ГБ, Node 20, авто-выкл 25.01.2027);
> - короткие пачки на 32 ядра → `e2b-par -n 4 "…"`, `modal-sh --cpu 32 "…"`;
> - публичные страницы без входа → `mcp__playwright__*` (:9333) или WebFetch.
> Chrome владельца — только сайт из `sitegate.py`, где вход нужен именно его (его банк, карта с CVC, подпись, госкабинет, его личные соцсети), и только пока его нет за компьютером. Его кабинет, куда можно добавить Таню вторым пользователем (Meta Business, TikTok Business Center, Search Console, Google Ads, App Store Connect, Stripe), — заявка фронту «добавить Таню», дальше работа в Chrome Тани.

> **Своя вкладка на агента (22.09.2026).** Демон узнаёт агента по `BU_AGENT` / `CLAUDE_CODE_SESSION_ID` / `CODEX_THREAD_ID` / `TMUX_PANE` и держит ему свою текущую вкладку: чужой `switch_tab` её больше не уводит. В Chrome Тани (`BU_AGENT_WINDOW=1`) у каждого агента своё окно. В Chrome владельца агентская вкладка фоновая, `switch_tab` её на передний план не выдёргивает (`BU_ACTIVATE=0`). Закрыл вспомогательную вкладку → следующая команда вернётся в свою основную. Вкладки агентов, простоявших 30 мин, демон закрывает сам. `ensure_real_tab()` у агента остаётся в своей вкладке. Без id (кроны) — старая общая вкладка. Очередь flock остаётся: один скрипт за раз на браузер.

Easiest and most powerful way to interact with the browser. **Read this file in full before using or editing the harness** — it has to be in context.

## Fast start

Read `helpers.py` first. For first-time install or reconnect/bootstrap, read `install.md` first.

```bash
browser-harness <<'PY'
open_url("https://docs.browser-use.com")   # грузит, только если своя вкладка ещё не на этой странице
print(page_info())
PY
```

- Invoke as `browser-harness` — it's on `$PATH`. No `cd`, no `uv run`.
- **Агент (сессия Claude/Codex/tmux) — `open_url(url)`.** Демон держит агенту ОДНУ фоновую вкладку между скриптами. Следующий скрипт продолжает на той же странице: без `new_tab`, без `close_tab`, без повторной загрузки.
- Без id агента (кроны) `open_url` сам откроет `new_tab`, чтобы не затереть активную вкладку пользователя.

## Работать как человек (закон владельца 01.10.2026)

Владелец: «вместо того чтобы на одной странице клацать несколько полей, ты постоянно её перезагружаешь… люди так не релодят страницу постоянно». Частые перезагрузки и новые вкладки — лишнее время и сигнал бота (LinkedIn уже блокировал аккаунт).

- **Одна вкладка на задачу.** Закрывать её `finish_task()` в конце ЗАДАЧИ. Конец скрипта вкладку не закрывает.
- **Перед навигацией посмотри, где ты:** `open_url` сам проверит URL. Перезагрузка — только `open_url(url, reload=True)` и только с причиной (страница сломалась, нужен свежий кэш).
- **Несколько полей одной формы — в одном скрипте**, на той же странице: заполнил → `human_pause()` → следующее → сохранил.
- **Проверять результат без перезагрузки:** `screenshot()` или `js(...)` на текущей странице. Reload «для проверки» запрещён; исключение — страница, которая сама отдаёт кэш (LinkedIn About без `?param`), один раз.
- **Внутри SPA (LinkedIn, Facebook, Gmail) переходить кликом по ссылке или кнопке**, как человек. `goto` нужен, только когда ссылки на экране нет.
- **Ритм:** `human_pause()` между кликами (0,8–2,5 с), длиннее между отправками. Пачки короткие.
- Капча, проверка личности, «unusual activity» → стоп, скриншот, доклад. Не повторять.
- **Субагенты одной сессии делят CLAUDE_CODE_SESSION_ID, а значит и вкладку.** Каждому фоновому агенту — свой `BU_AGENT=<имя>` перед `browser-harness`, иначе они перебивают друг другу страницу.

The code is the doc.

Available interaction skills:
- `interaction-skills/connection.md` — startup sequence, tab visibility, omnibox popup fix

Available domain skills:
- `tiktok/upload.md`

## Человеческий ввод по умолчанию (законы владельца 08.12.2026)

Владелец: «иногда он включается и работает нормально, а иногда просто всё по старинке, клики по точкам … нам подсносят мои профили» и «если он ждёт какой-то загрузки, то он может мышкой пошарудить немножко от нетерпения … мы стараемся работать не через запреты, а через инструкции». Поэтому весь ввод в браузере уже человеческий сам по себе — пиши скрипт обычными функциями, helpers сделает остальное (`human.py` + `human_guard.py`).

**Как кликать и печатать.** Обычные функции работают как человек:

```python
open_url(url); human_wait_page()            # пока грузится — мышь шевелится; потом 1,5–4 с «осмотреться»
click(x, y)                                 # курсор по кривой, точка сдвигается внутри той же кнопки, заминка, кнопка зажата 60–170 мс
human_click("#next")                        # то же по CSS-селектору (сам докрутит колесом до элемента)
human_click_text("Опубликовать")            # по видимому тексту кнопки или пункта
human_fill("#title", "Текст")               # клик в поле, выделить, стереть, набрать по буквам
type_text("ещё текст")                      # набор по буквам; длиннее 400 символов — пауза и вставка целиком
press_key("Enter")                          # с короткой паузой перед клавишей
scroll(600, 400, dy=500)                    # курсор к месту и колесо рывками
wait(3); human_pause()                      # ожидание с шевелением мыши, курсор потом на прежнем месте
human_fidget(5, why="жду ответ")            # то же явно: подёргивания, наведение на соседние ссылки, прокрутка туда-обратно
```

**Живость (13.12, владелец: «затупы мышкой, движения, чехарда мышкой, клики не по центру кнопок и тп!!!!»).** Сами, без вызовов:
- клик никогда не ровно в центр: у сеанса свой «прицел» и разброс; точку `click(x, y)` от скрипта (центр кнопки) слой сдвигает внутри той же кнопки;
- над кнопкой заминка 0,3–1,5 с с микродрожью руки; изредка промах мимо кнопки на 4–16 px и поправка (10%), крюк в сторону по дороге (12%), «отвлёкся» на 2–5 с (4%); в открытом меню и списке — без промахов и крюков;
- набор: свой темп на каждое слово, редкие опечатки соседней клавишей с исправлением Backspace (≈ 1 на 80 букв); ссылки, почта, логины, пароли, код — без опечаток; `human_type(text, typos=False)` — выключить;
- чтение ленты: на первой странице площадки за скрипт — почитать ленту колесом и вернуться наверх (70%); перед кликом «Опубликовать»/Post/Share/Send/Reply — перечитать набранное 1,2–3,5 с, после — посмотреть ленту 3–7 с; явно — `human_read(8)` (вернётся к исходной прокрутке, `back=False` — остаться);
- сырой перенос мыши `cdp(…mouseMoved…)` на площадке идёт по кривой, без прыжка.
Ждать в коде для харнесса — `wait()`, не `time.sleep()`: только `wait` шевелит мышью. Вероятности для проверок: `BH_HUMAN_MISS_P`, `BH_HUMAN_DETOUR_P`, `BH_HUMAN_TYPO_P`, `BH_HUMAN_DISTRACT_P`, `BH_HUMAN_READ=0` (в Playwright `PW_HUMAN_…`).

`js("….click()")` и `js("…dispatchEvent(new MouseEvent('click'))")` на площадках с аккаунтами тоже приходят на страницу как клик курсором по тому же элементу (скрытая ссылка скачивания — обычным JS-кликом с записью в журнал). Курсорные клики выполняются после того, как выражение `js(...)` отработало: цепочку «кликнул → меню открылось → кликнул пункт» пиши отдельными вызовами (`human_click(...)`, затем `human_click_text(...)`), так каждый следующий элемент уже будет на экране. Прямые `cdp("Input.dispatchMouseEvent", …mousePressed)` и `cdp("Input.insertText", …)` там же сначала доводят курсор и набирают по буквам.

**Площадки с аккаунтами** — `human_sites.txt` (Facebook и Marketplace, Messenger, Instagram, Threads, LinkedIn, YouTube, TikTok, Kijiji, Google, X, Reddit, Pinterest, Quora, Medium, Craigslist, Nextdoor, WhatsApp, Telegram Web, Upwork, Fiverr, Bark, Indeed). Один список на харнесс, claw и Playwright; новая площадка — строкой туда и `./install-human.sh`.

**Когда нужен именно сырой ввод** (поле, которое реагирует только на прямой ввод, отладка): оберни это место и назови причину — она уйдёт в журнал:

```python
with raw_input("редактор не принимает посимвольный ввод"):
    cdp("Input.insertText", text=long_markdown)
```

**Как ждать.** `wait()`, `human_pause()`, `wait_for_load()` и `human_wait_page()` сами шевелят мышью, пока ждут: мелкие подёргивания, курсор на соседние ссылки и кнопки без клика, изредка прокрутка чуть вниз и назад. К концу паузы курсор возвращается на прежнюю точку, так что «подвёл → подождал → нажал» попадает куда нужно. В фоновой вкладке мышь не доходит — там просто пауза.

**Журнал** `~/.local/state/browser-harness/human.log`: время, агент, профиль, сайт, что сделано (`raw-click→human`, `insertText→human`, `js-click→human`, `fidget`, `raw-…` с причиной; с 13.12 там же строки `hlog`: промах, заминка, точка клика от центра, опечатка, чтение ленты). Шаги курсора — строки `human ЧЧ:ММ:СС` в выводе скрипта.

**Playwright MCP :9333** (`mcp__playwright__*`) ведёт себя так же — человеческий ввод вшит в сам MCP (`playwright/pw_human.js`, вставка `patch_mcp.py`, обёртка `playwright-mcp-agent` ставит её на каждом старте):
- `browser_click`, `browser_type`, `browser_fill_form`, `browser_hover`, `browser_mouse_click_xy` идут курсором и по буквам; `browser_navigate` и `browser_wait_for` ждут с шевелением мыши;
- в `browser_run_code_unsafe` так же работают `locator.click()`, `page.fill()`, `page.mouse.click()`, `page.waitForTimeout()`; там же объект `human`: `await human.wait(3)`, `await human.read(8)`, `await human.scroll(400)`, `await human.move(x, y)`, сырой ввод — `await human.raw('причина', async () => …)`; живость та же, что в харнессе (промах, крюк, заминка, клик не в центр, опечатки, чтение ленты);
- JS-клик в `browser_evaluate` на площадке с аккаунтом приходит на страницу кликом курсора.
- Если процесс MCP сессии запущен до 08.12 17:05, хук `playwright/pw_human_hook.py` подскажет готовый человеческий клик для `browser_run_code_unsafe`.

**Проверка:** `tests/human_page.html` + `tests/human_e2e.py` (харнесс, tanya-harness; вторая часть — 14 проверок живости по странице и журналу), `tests/pw_human_e2e.js <cdp>` (живость Playwright), `tests/pw_mcp_e2e.js` (Playwright MCP). Сухой прогон настоящего публикатора: `THREADS_DRY_COMPOSE=1 python3 reels/tools/threads_web_post.py … --dry-run` (phone-content) — подпись набирается в Threads и окно закрывается без публикации. Норма: mousemove > 50, недоверенных событий 0, интервалы между буквами разные, во время `wait(4)` мышь шевелится. Капчи этим не проходим: галочка или Turnstile — один обычный клик, остальное — по `captcha-path-order-1117.md`.

## Tool call shape

```bash
browser-harness <<'PY'
# any python. helpers pre-imported. daemon auto-starts.
PY
```

`run.py` calls `ensure_daemon()` before `exec` — you never start/stop manually unless you want to.

### Remote browsers

Use remote for **parallel sub-agents** (each gets its own isolated browser via a distinct `BU_NAME`) or on a headless server. `BROWSER_USE_API_KEY` must be set. `start_remote_daemon`, `list_cloud_profiles`, `list_local_profiles`, `sync_local_profile` are pre-imported.

```bash
browser-harness <<'PY'
start_remote_daemon("work")                               # default — clean browser, no profile
# start_remote_daemon("work", profileName="my-work")      # reuse a cloud profile (already logged in)
# start_remote_daemon("work", profileId="<uuid>")         # same, but by UUID
# start_remote_daemon("work", proxyCountryCode="de", timeout=120)   # DE proxy, 2-hour timeout
# start_remote_daemon("work", proxyCountryCode=None)      # disable the Browser Use proxy
PY

BU_NAME=work browser-harness <<'PY'
new_tab("https://example.com")
print(page_info())
PY
```

`start_remote_daemon` prints `liveUrl` and auto-opens it in the local browser (if a GUI is detected) so the user can watch along. Headless servers print only — share the URL with the user. The daemon `PATCH`es the cloud browser to `stop` on shutdown, which persists profile state. Running remote daemons bill until timeout.

Profiles (cookies-only login state) live in `interaction-skills/profile-sync.md` — covers `list_cloud_profiles()`, the chat-driven "which profile?" pattern, and `sync_local_profile()` for uploading a local Chrome profile.

### Which browser (rule of 09.09.2026)

- **Public web** (Google, participant sites, anything that needs no login of the owner): do NOT use this harness — it drives the owner's personal Chrome and steals the cursor. Use `mcp__playwright__*` (invisible agent Chrome :9333) or WebFetch/WebSearch.
- **Facebook / Instagram / persona Tanya's sessions**: `tanya-harness <<'PY' ... PY` — same helpers, the script is sent over SSH to claw (10.0.0.141), where her Chrome (:9335, logged in) lives. Never open FB/IG in the owner's Chrome for research.
- **Owner's logged-in sessions** (Cloudflare, Google Console, adm.tools, …) on the owner's explicit request only: plain `browser-harness`.

### Токен Meta и Ads Manager (правило 26.11.2026)

Владелец 26.11: «постоянно у меня на компе открываются ads-менеджеры… скрытые в фоне… перехватывает мне управление». Скрипты и агенты открывали Ads Manager ради `window.__accessToken` и оставляли вкладку или окно висеть.

- Ads Manager открывать **только** через помощники, на секунды: `with meta_ads_tab(act=…, business_id=…, context=None) as m: m.get("act_<id>/campaigns", fields="name,status", limit=50)`. Один запрос — `meta_graph(path, act=…, **params)`. Вкладка закрывается на выходе из `with`, на ошибке и на SIGTERM; помощник ждёт, пока Chrome её уберёт. Кабинет передавай явно (`act`): без него Ads Manager сам уходит на последний открытый кабинет.
- Graph читается только изнутри страницы (`m.get`): токен Ads Manager привязан к сессии браузера, запрос из Python с ним Graph отвергает («Invalid request», проба 26.11). Только GET: `method=`, `/batch`, полный URL и `access_token` в пути отклоняются; токен в ссылках `paging` вычищен. В кабинетах ничего не менять.
- Сам токен — `meta_graph_token(act=…)` (вкладка закрывается до возврата). Токен на диск, в лог, в вывод и в отчёт не писать.
- `goto`/`new_tab`/`background_tab` на adsmanager.facebook.com ради токена запрещены; держать вкладку Ads Manager между проходами таймера запрещено. Свой JS во вкладке — через `m.sid` внутри `with`.
- Страховка в демоне: вкладку, созданную через демон (своя вкладка агента или `Target.createTarget` любого скрипта, в любом browser context, включая mstinnova), которая стоит на Ads Manager и к которой не обращались 2 минуты (`BU_ADS_IDLE`, 120 с), демон закрывает сам — так убирается и окно скрипта, убитого по таймауту. Строка `ads_sweep: … closed` в `/tmp/bu-default.log`. Вкладки владельца (демон их не создавал) и вкладки-передачи «👉» он не трогает.

### Queue

`browser-harness` and `tanya-harness` hold `flock /tmp/bu-<BU_NAME>.lock` for the whole script: one script per profile at a time, others wait up to `BU_LOCK_WAIT` (900 s), then exit 75 ("did not get the browser", not "browser broken"). Keep scripts short. Your own agent tab survives between scripts, so the next script continues on the same page (`open_url`). Close the tab once, at the end of the task (`finish_task()`), and close any extra helper tab you opened yourself. Never spin a second driver on the same profile.

### Аренда Chrome владельца на задачу (правило 26.11.2026)

Владелец 26.11 23:16: «один агент в фейсбуке посты делает, другой дёргает ads manager… раздублитесь, договоритесь друг с другом». Замок `flock` держит только один вызов; между вызовами чужая задача вклинивалась, и окна с вкладками перемешивались. Теперь Chrome владельца (профиль `default`, :9222) в каждый момент **у одной задачи**:

- Первый вызов задачи берёт аренду: кто держит, зачем (`BH_OWNER_WHY`), с какого времени. Каждый следующий вызов продлевает её. Без вызовов она живёт 10 минут и снимается сама; пока вызов идёт, не стареет.
- `finish_task()` в конце задачи снимает аренду сразу, следующая задача из очереди заходит в течение 2 секунд. Не зовёшь `finish_task()` — держишь Chrome ещё 10 минут после последнего вызова.
- Держатель — `BH_LEASE_HOLDER`, иначе имя в term-hub (`TERM_HUB_NAME`), иначе сессия агента (субагенты одной сессии — одна задача), иначе `BU_AGENT` крона, иначе юнит systemd.
- Занято чужой задачей: агент ждёт в очереди до `BH_LEASE_WAIT` секунд (по умолчанию 90), по порядку прихода; не дождался — **код 75** и строка «занят задачей «…» (зачем), держит с ЧЧ:ММ, последний вызов ЧЧ:ММ, снимется сама в ЧЧ:ММ». Окна и вкладки ждущего в Chrome не появляются: отказ случается до подключения к Chrome. Агент на 75 делает другую часть работы и повторяет позже; держателя не трогает.
- Кроны и таймеры ждут в очереди до 10 минут, но не дольше своего `BU_LOCK_WAIT` (скрипт задаёт его под свой внешний `timeout`). Не дождались — код 75: это не сбой, проход пропустить или повторить позже **без инцидента** (27.11: li-grocery и owner-social-li писали инциденты на 75).
- Держит крон или таймер, а в очереди кто-то ждёт: через 150 секунд без его вызова аренда уходит очереди (27.11: таймер с проходом каждые 5 минут иначе держал Chrome час).
- Держит агент, а в очереди кто-то ждёт: через **3 минуты без вызовов** (`BH_LEASE_HANDOFF_IDLE`, сек) аренда уходит первому в очереди сама. Вкладка держателя остаётся открытой, снимается только аренда. Следующий вызов бывшего держателя встаёт в очередь и получает код 75 со строкой «ваша аренда ушла очереди в ЧЧ:ММ после N без вызовов». Ждёшь владельца или клиента — `finish_task()` сразу, потом снова встанешь в очередь (29.11: upmove-dns-resend-1129 молчал с 21:56 до 22:03, агент книг ждал в очереди 9 минут).
- **Предел держания — 10 минут подряд, когда в очереди кто-то ждёт** (`BH_LEASE_HOLD_CAP`, сек; 05.12). Касается всех: крона, таймера и агента. Держишь Chrome дольше 10 минут с момента взятия аренды, а в очереди ждут — аренда уходит первому в очереди сразу после твоего текущего вызова (идущий вызов не прерывается, вкладка остаётся). Твой следующий вызов встаёт в конец очереди и ждёт (таймер после такой уступки — до 12 минут, но не дольше своего `BU_LOCK_WAIT`; агент — `BH_LEASE_WAIT`); дождался — продолжаешь, предел считается заново. Код 75 в этом случае пишет «ваша аренда ушла очереди … предел». Без ждущих предела нет. Длинную работу в Chrome владельца делай кусками и зови `finish_task()` между ними (05.12 00:01–00:29 gsc-request-indexing и 04.12 23:24–23:37 mmix-ad-comments делали вызов за вызовом, уступка за простой не срабатывала, агенты и omni-tiktok стояли в очереди).
- Владелец сам (человек в терминале, его живой ChatGPT-коннектор) аренду не берёт и не ждёт. Замок «владелец за компьютером» (`owner-at-desk`, nightgate) и ночное окно 23:00–07:00 проверяются раньше аренды.
- Статус: `browser-harness lease status` (или `python3 /home/llm/Developer/browser-harness/lease.py status`; `--json` для пульта) — кто держит, его простой, когда Chrome уйдёт очереди, кто ждёт и сколько, последняя передача за простой. Снять зависшую аренду чужой задачи (только фронт, после проверки, что держатель не работает): `lease.py release --force --why "<почему>"`.
- Журнал `~/.local/state/browser-harness/lease.log`: `TAKE` (взял), `WAIT` (встал в очередь), `BUSY75` (отказ), `RELEASE` (снял: finish_task, простой 10 мин, «уступил очереди» после 3 мин без вызовов при ждущих или «предел держания» после 10 мин подряд при ждущих). Состояние — `lease-default.json` там же.
- Скрипты, импортирующие `helpers` напрямую мимо обёртки, берут и продлевают аренду сами при вызовах в Chrome (раз в 30 с).

### Downloads (закон владельца 25.07 и 02.10.2026)

На Chrome владельца `Browser.setDownloadBehavior` / `Page.setDownloadBehavior` запрещены полностью, демон их отклоняет. Причина в Chromium: первый же такой вызов (любой behavior, даже `default`) до перезапуска Chrome подменяет менеджер загрузок профиля на `DevToolsDownloadManagerDelegate`, а тот не умеет `OpenDownload`/`ShowDownloadInShell` — у владельца «Открыть» и «Показать в папке» молча перестают работать для всех файлов. С `allow` к тому же все его загрузки уходят в папку агента. Обе беды были 25.07 и 01–02.10.2026, лечится только перезапуском Chrome.

- Файл по клику на странице (`<a download>`, blob:, data:) → `path = download(lambda: click(x, y))`: хук перехватывает ссылку и берёт байты `fetch`'ем с куками страницы, менеджер загрузок Chrome не участвует.
- Файл по прямому URL → `fetch_file(url, dest_dir=None, name=None)`.
- Сервер отдаёт файл только на POST-форму или навигацию → агентский Chrome (:9333), там перестановка папки допустима.
- Диагностика: `grep blocked /tmp/bu-default.log`; если «Открыть» в Chrome владельца мёртвое — кто-то вызвал setDownloadBehavior мимо демона, нужен перезапуск Chrome (с согласия владельца).

## Search first

After cloning the repo, search `domain-skills/` first for the domain you are working on before inventing a new approach.

Only if you start struggling with a specific mechanic while navigating, look in `interaction-skills/` for helpers. The available interaction skills are:
- `cookies.md`
- `cross-origin-iframes.md`
- `dialogs.md`
- `downloads.md`
- `drag-and-drop.md`
- `dropdowns.md`
- `iframes.md`
- `network-requests.md`
- `print-as-pdf.md`
- `profile-sync.md`
- `screenshots.md`
- `scrolling.md`
- `shadow-dom.md`
- `tabs.md`
- `uploads.md`
- `viewport.md`

Useful commands:

```bash
rg --files domain-skills
rg -n "tiktok|upload" domain-skills
```

## Always contribute back

**If you learned anything non-obvious about how a site works, open a PR to `domain-skills/<site>/` before you finish. Default to contributing.** The harness gets better only because agents file what they learn. If figuring something out cost you a few steps, the next run should not pay the same tax.

Examples of what's worth a PR:

- A **private API** the page calls (XHR/fetch endpoint, request shape, auth) — often 10× faster than DOM scraping.
- A **stable selector** that beats the obvious one, or an obfuscated CSS-module class to avoid.
- A **framework quirk** — "the dropdown is a React combobox that only commits on Escape", "this Vue list only renders rows inside its own scroll container, so `scrollIntoView` on the row doesn't work — you have to scroll the container".
- A **URL pattern** — direct route, required query params (`?lang=en`, `?th=1`), a variant that skips a loader.
- A **wait** that `wait_for_load()` misses, with the reason.
- A **trap** — stale drafts, legacy IDs that now return null, unicode quirks, beforeunload dialogs, CAPTCHA surfaces.

### What a domain skill should capture

The *durable* shape of the site — the map, not the diary. Focus on what the next agent on this site needs to know before it starts:

- URL patterns and query params.
- Private APIs and their payload shape.
- Stable selectors (`data-*`, `aria-*`, `role`, semantic classes).
- Site structure — containers, items per page, framework, where state lives.
- Framework/interaction quirks unique to this site.
- Waits and the reasons they're needed.
- Traps and the selectors that *don't* work.

### Do not write

- **Raw pixel coordinates.** They break on viewport, zoom, and layout changes. Describe how to *locate* the target (selector, `scrollIntoView`, `aria-label`, visible text) — never where it happened to be on your screen.
- **Run narration** or step-by-step of the specific task you just did.
- **Secrets, cookies, session tokens, user-specific state.** `domain-skills/` is shared and public.

## What actually works

- **Screenshots first**: use `screenshot()` to understand the current page quickly, find visible targets, and decide whether you need a click, a selector, or more navigation.
- **Clicking**: `screenshot()` → look → `click(x, y)` → `screenshot()` again to verify the result. Coordinate clicks pass through iframes/shadow/cross-origin at the compositor level.
- **Bulk HTTP**: `http_get(url)` + `ThreadPoolExecutor`. No browser for static pages (249 Netflix pages in 2.8s).
- **Navigation**: `open_url(url)` (reuses the current page, waits for load). Raw `goto` + `wait_for_load()` only when you really need a fresh navigation.
- **Wrong/stale tab**: `ensure_real_tab()`. Use it when the current tab is stale or internal; the daemon also auto-recovers from stale sessions on the next call.
- **Verification**: `print(page_info())` is the simplest "is this alive?" check, but screenshots are the default way to verify whether a visible action actually worked.
- **DOM reads**: use `js(...)` for inspection and extraction when the screenshot shows that coordinates are the wrong tool.
- **Iframe sites** (Azure blades, Salesforce): `click(x, y)` passes through; only drop to iframe DOM work when coordinate clicks are the wrong tool.
- **Auth wall**: redirected to login → `fill_saved_password()` in the password field (Chrome's saved login), then submit. Only if it returns False → stop and ask the user. Don't type credentials from screenshots.
- **Raw CDP** for anything helpers don't cover: `cdp("Domain.method", **params)`.

## Design constraints

- **Coordinate clicks default.** `Input.dispatchMouseEvent` goes through iframes/shadow/cross-origin at the compositor level.
- **Connect to the user's running Chrome.** Don't launch your own browser.
- **`cdp-use` is only for `CDPClient.send_raw`.** Prefer raw CDP strings over typed wrappers.
- **`run.py` stays tiny.** No argparse, subcommands, or extra control layer.
- **Helpers stay short.** Browser primitives in `helpers.py`; daemon/bootstrap and remote session admin live in `admin.py`.
- **Don't add a manager layer.** No retries framework, session manager, daemon supervisor, config system, or logging framework.

## Architecture

```text
Chrome / Browser Use cloud -> CDP WS -> daemon.py -> /tmp/bu-<NAME>.sock -> run.py
```

- Protocol is one JSON line each way.
- Requests are `{method, params, session_id}` for CDP or `{meta: ...}` for daemon control.
- Responses are `{result}` / `{error}` / `{events}` / `{session_id}`.
- `BU_NAME` namespaces socket, pid, and log files.
- `BU_CDP_WS` overrides local Chrome discovery for remote browsers.
- `BU_BROWSER_ID` + `BROWSER_USE_API_KEY` lets the daemon stop a Browser Use cloud browser on shutdown.

## Gotchas (field-tested)

- **Functions you define in the script cannot see each other (07.11.2026, `NameError: name 'val' is not defined`).** `run.py` does `exec(sys.stdin.read())` inside `main()`, so top-level `def`/`import` in your script land in a locals dict while a function body resolves names through the module globals. Helpers (`js`, `open_url`, …) are fine; your own helpers and `import json` are not. Put the whole script inside one `def _run(): …` and call `_run()` at the end — closures see everything.
- **Chrome 144+ `chrome://inspect/#remote-debugging` does NOT serve `/json/version`.** Read `DevToolsActivePort` instead.
- **Try attaching before asking for setup.** If `uv run browser-harness` already works, skip the remote-debugging instructions entirely. Decide what to escalate from the harness's error message, not from whether Chrome is visibly running.
- **The remote-debugging checkbox is per-profile sticky in Chrome.** Once ticked on a profile, every future Chrome launch auto-enables CDP — only navigate to `chrome://inspect/#remote-debugging` when `DevToolsActivePort` is genuinely missing on a fresh profile.
- **The first connect may block on Chrome's Allow dialog.** If setup hangs, explicitly tell the user to click `Allow` in Chrome if it appears, then keep polling for up to 30 seconds instead of treating follow-on errors as a new failure.
- **`DevToolsActivePort` can exist before the port is actually listening.** Treat connection refused as "still enabling" and keep polling for up to 30 seconds.
- **Chrome may open the profile picker before any real tab exists.** If Chrome opens both a profile picker and the remote-debugging page, tell the user to choose their normal profile first, then tick the checkbox and click `Allow` if shown.
- **On macOS, if Chrome is already running, prefer AppleScript `open location` over `open -a ... URL`.** It reuses the current profile and avoids creating an extra startup path through the profile picker.
- **Omnibox popups are fake `page` targets.** Filter `chrome://omnibox-popup...` and other internals when you need a real tab.
- **CDP target order != Chrome's visible tab-strip order.** Use UI automation when the user means "the first/second tab I can see"; `Target.activateTarget` only shows a known target.
- **Default daemon sessions can go stale.** `ensure_real_tab()` re-attaches to a real page.
- **A foreign tab you attach to by `target_id` can have a dead renderer** (06.11.2026: WhatsApp Web, Ads Manager in a background window — no dialog, `Target.*` answers, every `Runtime.*` waits the full 60 s). The daemon only self-heals its own agent tab. For foreign tabs use `live_tab("web.whatsapp.com", url=...)` (or `tab_alive(tid)` + `heal_tab(tid, ...)`): 10 s probe, then close and reopen the same URL in the same browser context — cookies/session survive, no relogin. Give the fresh page time to load before reading it.
- **`no close frame received or sent` usually means a stale daemon / websocket.** Restart the daemon once with:
  `uv run python - <<'PY'`
  `from admin import restart_daemon`
  `restart_daemon()`
  `PY`
  before assuming setup is wrong.
- **If `restart_daemon()` also hangs**, kill Chrome entirely (`pkill -9 -f "Google Chrome"`), clean sockets (`rm -f /tmp/bu-default.sock /tmp/bu-default.pid`), reopen Chrome (`open -a "Google Chrome"`), wait 5s, then reconnect. This resets all CDP state.
- **Browser Use API is camelCase on the wire.** `cdpUrl`, `proxyCountryCode`, etc.
- **Remote `cdpUrl` is HTTPS, not ws.** Resolve the websocket URL via `/json/version`.
- **Stop cloud browsers with `PATCH /browsers/{id}` + `{\"action\":\"stop\"}`.**
- **After every meaningful action, re-screenshot before assuming it worked.** Use the image to verify changed state, open menus, navigation, visible errors, and whether the page is in the state you expected.
- **Use screenshots to drive exploration.** They are often the fastest way to find the next click target, notice hidden blockers, and decide if a selector is even worth writing.
- **Prefer compositor-level actions over framework hacks.** Try screenshots, coordinate clicks, and raw key input before adding DOM-specific workarounds.
- **If you need framework-specific DOM tricks, check `interaction-skills/` first.** That is where dropdown, dialog, iframe, shadow DOM, and form-specific guidance belongs.

## Interaction notes

- `interaction-skills/` holds reusable UI mechanics such as dialogs, tabs, dropdowns, iframes, and uploads.
- `domain-skills/` holds site-specific workflows and should be updated when you discover reusable patterns for a website.
