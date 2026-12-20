#!/usr/bin/env python3
"""Kufar Radar Telegram monitor. Python 3.10+."""
import json, os, time, logging, shutil
from pathlib import Path
from threading import Lock
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import telebot
from telebot import types

TOKEN=os.getenv("TELEGRAM_BOT_TOKEN","").strip()
MINI_URL=os.getenv("MINI_APP_URL","https://kufarminiapp2.vercel.app/").strip()
INTERVAL=max(60,int(os.getenv("POLL_SECONDS","180")))
PAGE_SIZE=max(20,min(100,int(os.getenv("KUFAR_PAGE_SIZE","40"))))
DB=Path(os.getenv("KUFAR_DB_PATH","searches.json"))
API="https://cre-api.kufar.by/ads-search/v1/engine/v1/search/rendered-paginated"
HEADERS={"User-Agent":"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36","Accept":"application/json","Accept-Language":"ru","Origin":"https://www.kufar.by","Referer":"https://www.kufar.by/"}
# IDs verified against publicly available Kufar category references; unknown leaf IDs use known parent where possible.
CAT_IDS={"realty":1000,"realty/1":1010,"auto":2000,"auto/0":2010,"electronics":5000,"appliances":15000,"kids":12000,"furniture":21000,"construction":14000,"computers":16000,"computers/0":16040,"computers/1":16020,"computers/2":16030,"computers/3":16010,"phones":17000,"phones/0":17010}
REGIONS={"Брест":1,"Брестская область":1,"Гомель":2,"Гомельская область":2,"Гродно":3,"Гродненская область":3,"Могилев":4,"Могилевская область":4,"Минская область":5,"Витебск":6,"Витебская область":6,"Минск":7}
lock=Lock()
http=requests.Session()
retry=Retry(total=3,connect=3,read=3,status=3,backoff_factor=1,
            status_forcelist=(429,500,502,503,504),allowed_methods=frozenset(["GET"]),
            respect_retry_after_header=True)
adapter=HTTPAdapter(max_retries=retry,pool_connections=4,pool_maxsize=4)
http.mount("https://",adapter)
http.mount("http://",adapter)
logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"),format="%(asctime)s %(levelname)s %(message)s")
log=logging.getLogger("kufar")
if not TOKEN: raise SystemExit("Не задан TELEGRAM_BOT_TOKEN в .env")
bot=telebot.TeleBot(TOKEN,parse_mode="HTML")

def load_db():
    if not DB.exists(): return {"users":{}}
    try:
        data=json.loads(DB.read_text("utf-8"))
        if isinstance(data,dict): data.setdefault("users",{}); return data
    except Exception:
        backup=DB.with_suffix(DB.suffix+".broken")
        try: shutil.copy2(DB,backup)
        except Exception: pass
        log.exception("Повреждён файл базы; создана резервная копия")
    return {"users":{}}

def save_db(data):
    DB.parent.mkdir(parents=True,exist_ok=True)
    tmp=DB.with_suffix(DB.suffix+".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),"utf-8")
    tmp.replace(DB)

def user_searches(data,uid):
    return data["users"].setdefault(str(uid),{"searches":[]}).setdefault("searches",[])

def kb_main():
    k=types.ReplyKeyboardMarkup(resize_keyboard=True)
    k.add(types.KeyboardButton("🔎 Новый поиск",web_app=types.WebAppInfo(url=MINI_URL)))
    k.add(types.KeyboardButton("📋 Мои поиски"),types.KeyboardButton("ℹ️ Помощь"))
    return k

def searches_kb(uid):
    d=load_db(); rows=user_searches(d,uid)
    k=types.InlineKeyboardMarkup()
    ud=d["users"].get(str(uid),{})
    selected=ud.get("selected_profile_index")
    for i,r in enumerate(rows[:30]):
        mark="🟢 " if selected is not None and int(selected)==i else "📁 "
        k.add(types.InlineKeyboardButton(mark+str(r.get("name") or r.get("query") or "Профиль")[:38],callback_data=f"profile:{i}"),
              types.InlineKeyboardButton("▶",callback_data=f"run:{i}"),
              types.InlineKeyboardButton("✖",callback_data=f"del:{i}"))
    if rows: k.add(types.InlineKeyboardButton("🗑 Очистить все профили",callback_data="clear"))
    return k

def clean_record(r):
    if not isinstance(r,dict): return None
    r=dict(r)
    r["name"]=str(r.get("name") or r.get("query") or "Поиск Kufar")[:100]
    r["active"]=bool(r.get("active",True))
    r["seen"]=list(dict.fromkeys(str(x) for x in r.get("seen",[]) if x))[-3000:]
    return r

def region_id(r):
    locs=r.get("locations") or []
    if len(locs)!=1: return None
    x=locs[0]
    if isinstance(x,dict):
        token=str(x.get("token") or "")
        # Mini App stores both oblast (ob:) and city (ci:) tokens.
        # Kufar's API expects the numeric region id for either token type.
        if ":" in token:
            key=token.split(":",1)[1].lower()
            mapped={"brest":"1","gomel":"2","grodno":"3","mogilev":"4","minsk_obl":"5","vitebsk":"6","minsk":"7"}.get(key)
            if mapped: return mapped
        label=x.get("label","")
    else: label=str(x)
    for k,v in REGIONS.items():
        if k.lower() in str(label).lower(): return str(v)
    return None

def query_and_params(r):
    parts=[]
    q=r.get("query") or r.get("search") or ""
    if q: parts.append(str(q))
    cid=str(r.get("categoryId") or "")
    top=str(r.get("categoryTop") or "")
    cat=CAT_IDS.get(cid) or CAT_IDS.get(top)
    cname=r.get("category") or r.get("categoryName") or ""
    if cname and cname!="Все категории" and not cat: parts.append(str(cname))
    filters=r.get("filters") or {}
    for key,v in filters.items():
        # Selected filter values are used as a text fallback where Kufar's
        # structured filter parameter mapping is not available in this client.
        if key in ("sort","media","seller"):
            continue
        if isinstance(v,dict) and isinstance(v.get("values"),list):
            parts.extend(map(str,v["values"]))
    rg=region_id(r)
    if not rg:
        locs=r.get("locations") or []
        if locs:
            x=locs[0]; label=x.get("label","") if isinstance(x,dict) else str(x)
            if label and label.lower() not in ("вся беларусь","неважно","all"): parts.append(label)
    # An empty/whitespace query is a literal text search on Kufar and yields zero.
    # Omit query entirely for category-only or whole-catalogue searches.
    query_text=" ".join(dict.fromkeys(p.strip() for p in parts if p.strip()))
    params={"lang":"ru","size":str(PAGE_SIZE),"cur":"BYR","sort":"lst.d","cursor":""}
    if query_text:
        params["query"]=query_text
    if cat: params["cat"]=str(cat)
    if rg: params["rgn"]=rg
    lo=r.get("priceFrom"); hi=r.get("priceTo")
    try:
        if lo not in (None,"") or hi not in (None,""):
            params["prc"]="r:"+str(round(float(lo or 0)*100))+","+str(round(float(hi)*100) if hi not in (None,"") else 1000000000)
    except (ValueError,TypeError): pass
    return params

def get_price(ad):
    raw=ad.get("price_byn",ad.get("price",0))
    try:
        if isinstance(raw,str) and "." in raw: return float(raw)
        n=float(raw or 0)
        return n/100 if n>=1000 else n
    except (ValueError,TypeError): return 0.0

def fetch(r):
    params=query_and_params(r)
    resp=http.get(API,params=params,headers=HEADERS,timeout=(8,20))
    resp.raise_for_status()
    j=resp.json()
    ads=j.get("ads") if isinstance(j,dict) else None
    if ads is None and isinstance(j,dict): ads=j.get("items")
    if not isinstance(ads,list): raise ValueError("API ответил без массива ads/items")
    # Kufar may place the result count at the root or inside pagination;
    # accept the common field spellings and prefer a non-zero reported count.
    pg=j.get("pagination") or {}
    count_keys=("total","total_count","totalCount","count","total_ads","totalAds")
    candidates=[]
    for obj in (pg,j):
        if isinstance(obj,dict):
            for key in count_keys:
                value=obj.get(key)
                if value is not None:
                    try: candidates.append(int(value))
                    except (ValueError,TypeError): pass
    total=next((value for value in candidates if value>0),candidates[0] if candidates else None)
    log.info("Kufar HTTP %s ads=%s total=%s cat=%s query=%r",resp.status_code,len(ads),total,params.get("cat"),params.get("query"))
    return ads,total,params

def ad_id(a): return str(a.get("ad_id") or a.get("list_id") or a.get("id") or "")
def ad_link(a):
    link=a.get("ad_link") or a.get("url")
    return str(link) if link else "https://www.kufar.by/item/"+ad_id(a)

def ad_message(a):
    title=str(a.get("subject") or a.get("title") or "Объявление")
    price=get_price(a)
    price_text=(f"{price:g} BYN" if price else "Цена не указана")
    region=""
    for p in a.get("ad_parameters") or []:
        if p.get("p")=="region": region=str(p.get("vl") or "")
    return f"🆕 <b>{telebot.formatting.escape_html(title[:180])}</b>\n💰 {price_text}"+(f"\n📍 {telebot.formatting.escape_html(region)}" if region else "")+f"\n<a href=\"{ad_link(a)}\">Открыть на Kufar</a>"

def monitor():
    while True:
        try:
            # Serialize polling and DB writes so Mini App sync/delete cannot be
            # overwritten by a stale snapshot while network requests are running.
            with lock:
                data=load_db()
                changed=False
                for uid,ud in list(data["users"].items()):
                    selected_idx=ud.get("selected_profile_index")
                    for profile_idx,r in enumerate(ud.get("searches",[])):
                        # When a profile is selected in the bot, send alerts
                        # only for that profile. Other saved profiles remain intact.
                        if isinstance(selected_idx,int) and profile_idx!=selected_idx:
                            continue
                        if not r.get("active",True):
                            continue
                        try:
                            ads,total,_=fetch(r)
                            fresh=[]
                            seen=set(r.get("seen",[]))
                            for ad in ads:
                                aid=ad_id(ad)
                                if aid and aid not in seen:
                                    fresh.append(ad)
                                    seen.add(aid)
                            if not r.get("initialized"):
                                r["seen"]=list(seen)[-3000:]
                                r["initialized"]=True
                                changed=True
                                continue
                            for ad in fresh[:5]:
                                bot.send_message(int(uid),ad_message(ad),disable_web_page_preview=False)
                            if fresh:
                                log.info("Для %s найдено %s новых объявлений",r.get("name"),len(fresh))
                            r["seen"]=list(seen)[-3000:]
                            r["last_total"]=total
                            r["last_error"]=None
                            changed=True
                        except Exception as e:
                            r["last_error"]=str(e)[:250]
                            changed=True
                            log.exception("Ошибка поиска %s",r.get("name"))
                if changed:
                    save_db(data)
        except Exception:
            log.exception("Ошибка цикла мониторинга")
        time.sleep(INTERVAL)

@bot.message_handler(commands=["start","help"])
def start(m):
    bot.send_message(m.chat.id,"Kufar Radar запущен. Нажми «Новый поиск», настрой фильтры и сохрани поиск.\n\nКоманды: /searches — список, /diag — диагностика.",reply_markup=kb_main())

@bot.message_handler(commands=["searches"])
@bot.message_handler(func=lambda m:m.text=="📋 Мои поиски")
def show_searches(m):
    d=load_db(); rows=user_searches(d,m.from_user.id)
    if not rows: bot.send_message(m.chat.id,"Пока нет сохранённых поисков.",reply_markup=kb_main()); return
    lines=[]
    for i,r in enumerate(rows,1):
        lines.append(f"{i}. {telebot.formatting.escape_html(r.get('name','Поиск'))} — total: {r.get('last_total','ещё не проверен')}")
    bot.send_message(m.chat.id,"\n".join(lines),reply_markup=searches_kb(m.from_user.id))

@bot.message_handler(commands=["diag"])
def diag(m):
    d=load_db(); rows=user_searches(d,m.from_user.id)
    if not rows: bot.reply_to(m,"Нет сохранённых поисков."); return
    out=["Прямая проверка Kufar:"]
    for r in rows[:10]:
        name=telebot.formatting.escape_html(r.get("name","Поиск"))
        try:
            ads,total,params=fetch(r)
            query=telebot.formatting.escape_html(str(params.get("query",""))[:45])
            out.append(f"• <b>{name}</b>: HTTP OK; объявлений на странице={len(ads)}; всего={total if total is not None else 'не передано'}; cat={params.get('cat','—')}; rgn={params.get('rgn','—')}; запрос={query}")
        except Exception as e:
            out.append(f"• <b>{name}</b>: ОШИБКА API: {telebot.formatting.escape_html(str(e)[:180])}")
    bot.reply_to(m,"\n".join(out))

@bot.message_handler(func=lambda m:m.text=="ℹ️ Помощь")
def help_text(m): bot.send_message(m.chat.id,"Открой «Новый поиск», выбери категорию или «Все категории», укажи фильтры и сохрани. Бот проверяет новые объявления каждые "+str(INTERVAL)+" сек.",reply_markup=kb_main())

@bot.message_handler(content_types=["web_app_data"])
def web_data(m):
    try:
        payload=json.loads(m.web_app_data.data or "{}")
        action=payload.get("action")
        with lock:
            d=load_db(); rows=user_searches(d,m.from_user.id)
            if action=="sync":
                incoming=payload.get("searches") or []
                rows[:]=[x for x in (clean_record(v) for v in incoming) if x]
                save_db(d)
                bot.send_message(m.chat.id,f"Синхронизировано поисков: {len(rows)}.",reply_markup=kb_main())
            elif action=="start":
                r=clean_record(payload.get("search") or payload)
                if r:
                    rows.append(r); save_db(d)
                    bot.send_message(m.chat.id,"Поиск сохранён. Начинаю проверку Kufar.",reply_markup=kb_main())
            else: bot.send_message(m.chat.id,"Получены неизвестные данные Mini App.")
    except Exception:
        log.exception("Ошибка обработки данных Mini App")
        bot.send_message(m.chat.id,"Не удалось сохранить поиск. Проверь журнал бота.")

@bot.callback_query_handler(func=lambda c:c.data in ("clear","clear_yes","clear_no") or c.data.startswith(("del:","run:","profile:")))
def callbacks(c):
    try:
        if c.data=="clear":
            k=types.InlineKeyboardMarkup()
            k.add(types.InlineKeyboardButton("Да, удалить всё",callback_data="clear_yes"),types.InlineKeyboardButton("Отмена",callback_data="clear_no"))
            bot.answer_callback_query(c.id)
            bot.send_message(c.message.chat.id,"Точно удалить все профили поиска? Это нельзя отменить.",reply_markup=k)
            return
        if c.data=="clear_no":
            bot.answer_callback_query(c.id,"Отменено")
            return
        if c.data=="clear_yes":
            with lock:
                d=load_db(); ud=d["users"].setdefault(str(c.from_user.id),{"searches":[]})
                ud["searches"]=[]; ud.pop("selected_profile",None); save_db(d)
            bot.answer_callback_query(c.id,"Все профили очищены")
            bot.send_message(c.message.chat.id,"Все профили поиска удалены.",reply_markup=kb_main())
            return
        kind,idx=c.data.split(":"); idx=int(idx)
        with lock:
            d=load_db(); ud=d["users"].setdefault(str(c.from_user.id),{"searches":[]}); rows=user_searches(d,c.from_user.id)
            if idx<0 or idx>=len(rows): raise IndexError()
            selected=dict(rows[idx])
            if kind=="del":
                removed=rows.pop(idx)
                if ud.get("selected_profile_index")==idx:
                    ud["selected_profile_index"]=0 if rows else None
                elif isinstance(ud.get("selected_profile_index"),int) and ud["selected_profile_index"]>idx:
                    ud["selected_profile_index"]-=1
                save_db(d); bot.answer_callback_query(c.id,"Профиль удалён")
            elif kind=="profile":
                ud["selected_profile_index"]=idx; save_db(d)
                bot.answer_callback_query(c.id,"Профиль выбран")
                bot.send_message(c.message.chat.id,"Выбран профиль: <b>"+telebot.formatting.escape_html(selected.get("name","Поиск"))+"</b>\nНажми ▶ рядом с ним для проверки.",reply_markup=searches_kb(c.from_user.id))
                return
            else:
                bot.answer_callback_query(c.id,"Проверяю Kufar…")
        if kind=="run":
            a,t,p=fetch(selected); bot.send_message(c.message.chat.id,f"Проверка успешна: объявлений на странице {len(a)}, всего {t if t is not None else 'не определено'}.")
        elif kind=="del":
            bot.send_message(c.message.chat.id,"Профиль удалён.",reply_markup=searches_kb(c.from_user.id))
    except Exception as e:
        bot.answer_callback_query(c.id,"Ошибка: "+str(e)[:150],show_alert=True)

@bot.message_handler(func=lambda m:True)
def fallback(m): bot.send_message(m.chat.id,"Нажми «Новый поиск» или отправь /help.",reply_markup=kb_main())

if __name__=="__main__":
    import threading
    threading.Thread(target=monitor,daemon=True).start()
    log.info("Бот запущен. Интервал проверки: %s сек.; размер страницы: %s",INTERVAL,PAGE_SIZE)
    bot.infinity_polling(skip_pending=True,timeout=30,long_polling_timeout=30)
