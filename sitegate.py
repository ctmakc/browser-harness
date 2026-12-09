"""Фильтр сайтов для Chrome владельца (28.11.2026).

Владелец 28.11 00:00: «заебало, что агенты открывают мой браузер просто чтобы какие-то там капчи
поклацать или какую-то анкетку заполнить руками или ещё для какой-то мелочёвки».

Агенты и кроны открывают в Chrome владельца (профиль default, CDP :9222) только сайты, где нужен
его собственный вход: его соцсети, Google, банки, платёжки, госкабинеты, хостинги, его кабинеты
на площадках. Анкеты, регистрации, капчи, публичные страницы, сайты конкурентов и наши сайты —
в браузеры на компьютере Тани (tanya-harness, brand-harness <профиль>) или агентский Chrome :9333.
Отказ — код 77 до первой команды в Chrome, запись в ~/.local/state/browser-harness/site-gate.log.

Проходят всегда: человек в терминале без агента; чужой Chrome (BU_NAME≠default); внутренние
адреса (about:, chrome://). Сайта нет в списке, а вход владельца там правда нужен (его кабинет):
BH_OWNER_LOGIN="<сайт>: <чей кабинет и что там>" — пропуск пишется в журнал, журнал читает ночной разбор.
"""
import datetime as _dt
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

EXIT_CODE = 77
LOG = Path(os.environ.get("HOME", "/home/llm")) / ".local/state/browser-harness/site-gate.log"

# Сайты с входом владельца (суффикс домена). Основа — история его Chrome за 14–27.11 и журнал
# owner-chrome.log (913 задач): соцсети, Google, деньги, госкабинеты, хостинги, кабинеты площадок.
OWNER_LOGIN_SITES = (
    # Google и его сервисы (Search Console, Ads, Analytics, Business Profile, Drive, Flow)
    "google.com", "google.ca", "google.com.ua", "youtube.com", "googleadservices.com", "withgoogle.com",
    # соцсети и мессенджеры владельца
    "facebook.com", "instagram.com", "threads.com", "threads.net", "meta.com", "messenger.com",
    "whatsapp.com", "linkedin.com", "x.com", "twitter.com", "tiktok.com", "reddit.com", "telegram.org",
    "pinterest.com", "pinterest.ca",
    # ИИ-кабинеты владельца
    "claude.ai", "claude.com", "anthropic.com", "chatgpt.com", "openai.com", "heygen.com", "runwayml.com",
    "captions.ai",
    # Microsoft (Clarity, Bing Webmaster, почта)
    "microsoft.com", "live.com", "office.com", "bing.com", "outlook.com",
    # деньги
    "stripe.com", "paypal.com", "wealthsimple.com", "royalbank.com", "rbcroyalbank.com", "rbc.com",
    "interactivebrokers.com", "airwallex.com", "payoneer.com", "wise.com", "bankonloop.com", "ether.fi",
    "au10tixservices.com",
    # госкабинеты Канады (IRCC, GCKey, CRA, провинции)
    "gc.ca", "canada.ca", "alberta.ca", "ontario.ca",
    # домены, хостинги, серверы, код
    "namecheap.com", "ionos.com", "hostinger.com", "linode.com", "vultr.com", "contabo.com", "cloudflare.com",
    "cloudflareaccess.com", "github.com", "vercel.com", "godaddy.com", "oracle.com", "databricks.com",
    # рабочие кабинеты владельца
    "asana.com", "slack.com", "atlassian.com", "vonage.com", "seranking.com", "tickettailor.com",
    # 08.12 урок ОСМОЗГа №460: связки заявок (Zapier + TikTok Lead Generation) — его вход, агент жмёт сам
    "zapier.com",
    # кабинеты на площадках: тендеры, гранты, фриланс, объявления, отзывы
    "contra.com", "dorahacks.io", "devpost.com", "upwork.com", "bonfirehub.ca", "merx.com", "jaggaer.com",
    "ungm.org", "kijiji.ca", "yelp.ca", "yelp.com", "angi.com", "homeadvisor.com",
    # покупки и файлы владельца (30.11: по журналу пропусков — его кабинеты, открывал сам)
    "ebay.com", "ebay.ca", "amazon.ca", "amazon.com", "dropbox.com", "squarespace.com", "nebius.com",
    # наши продукты с кабинетом владельца
    "osmozg.com", "muginai.com", "finman.money",
)
INTERNAL = ("about:", "chrome://", "chrome-untrusted://", "devtools://", "chrome-extension://", "data:", "blob:")


def _env_is_owner_profile(env):
    if env.get("BU_NAME", "default") != "default":
        return False
    ws = env.get("BU_CDP_WS", "")
    return not ws or ":9222" in ws


def _in_agent(env):
    return any(env.get(k) for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "GEMINI_CLI", "CODEX_THREAD_ID", "BU_AGENT")) \
        or any(k.startswith("CODEX_") for k in env)


def _has_tty():
    try:
        fd = os.open("/dev/tty", os.O_RDWR)
        os.close(fd)
        return True
    except OSError:
        return False


def host_of(url):
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def owner_site(url):
    h = host_of(url)
    return bool(h) and any(h == d or h.endswith("." + d) for d in OWNER_LOGIN_SITES)


def decide(url, env=os.environ, tty=None):
    """(пускать?, причина)."""
    if not url or url.startswith(INTERNAL):
        return True, "внутренний адрес"
    if not _env_is_owner_profile(env):
        return True, "не Chrome владельца"
    if not _in_agent(env) and (tty if tty is not None else _has_tty()):
        return True, "человек в терминале"
    if owner_site(url):
        return True, "сайт с входом владельца"
    if (env.get("BH_OWNER_LOGIN") or "").strip():
        return True, "пропуск BH_OWNER_LOGIN"
    return False, f"{host_of(url) or url[:60]}: вход владельца там не нужен"


def _log(kind, url, reason, env):
    who = env.get("BU_AGENT") or env.get("CLAUDE_CODE_SESSION_ID") or f"ppid {os.getppid()}"
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write("\t".join([_dt.datetime.now().strftime("%F %T"), kind, who, url[:200], reason,
                               (env.get("BH_OWNER_LOGIN") or env.get("BH_OWNER_WHY") or "-")[:160].replace("\t", " ")])
                    + "\n")
    except OSError:
        pass


def check(url, env=os.environ, exit_on_block=True):
    ok, reason = decide(url, env)
    if ok:
        if reason == "пропуск BH_OWNER_LOGIN":
            _log("PASS-LOGIN", url, reason, env)
        return True
    _log("BLOCK77", url, reason, env)
    sys.stderr.write(
        f"browser-harness: Chrome владельца только для сайтов с его входом, код {EXIT_CODE}.\n"
        f"  {reason}.\n"
        "  Анкеты, регистрации, капчи, публичные и наши сайты → браузеры на компьютере Тани:\n"
        "    tanya-harness (Chrome Тани), BU_NAME=brand-<бренд> tanya-harness (браузер бренда),\n"
        "    публичный сбор → агентский Chrome :9333 (mcp__playwright__*) или WebFetch.\n"
        "  Вход владельца там правда нужен (его кабинет): BH_OWNER_LOGIN=\"<сайт>: <чей кабинет и что там>\".\n")
    if exit_on_block:
        raise SystemExit(EXIT_CODE)
    return False


if __name__ == "__main__":
    for u in sys.argv[1:]:
        print(decide(u))
