import os
import threading
import tempfile
import time
from io import BytesIO
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import List, Optional

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from cover import CoverSettings, CoverStore, MAX_BYTES, TZ, date_values
import previsioni


# ======================
# CONFIG da ENV
# ======================
WP_URL = os.getenv("WP_URL", "https://www.montagneepaesi.com/wp-json/wp/v2/posts")
WP_USER = os.getenv("WP_USER", "")
WP_APP_PASSWORD = os.getenv("WP_APP_PASSWORD", "")
WP_CATEGORY_ID = int(os.getenv("WP_CATEGORY_ID", "2496"))

REGIONE = os.getenv("REGIONE", "Lombardia")
RUN_HOUR = int(os.getenv("RUN_HOUR", "7"))
RUN_MINUTE = int(os.getenv("RUN_MINUTE", "0"))

API_URL = "https://api.open-meteo.com/v1/forecast"
IMG_DEFAULT_URL = os.getenv(
    "IMG_DEFAULT_URL",
    "https://www.montagneepaesi.com/wp-content/uploads/2025/09/Lombardia.jpg",
)
FONT_PATH = os.getenv(
    "FONT_PATH",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
FONT_REGULAR_PATH = os.getenv(
    "FONT_REGULAR_PATH",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
# 1 = usa l'infografica delle valli come immagine in evidenza (social) al posto della copertina
INFOGRAFICA_IN_EVIDENZA = os.getenv("INFOGRAFICA_IN_EVIDENZA", "0") == "1"

giorni_it = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
mesi_it = [
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
]


@dataclass
class Status:
    running: bool = False
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    last_error: Optional[str] = None
    last_post_url: Optional[str] = None


status = Status()
last_meteo: List[dict] = []
lock = threading.Lock()


cover_store = CoverStore(os.getenv("DATA_DIR", "/data"), IMG_DEFAULT_URL, FONT_PATH)
job_lock = threading.Lock()


def crea_immagine_con_titolo(values=None) -> str:
    # The scheduled job and panel preview use exactly the same renderer/settings.
    image = cover_store.render(values=values or date_values(regione=REGIONE))
    with tempfile.NamedTemporaryFile(prefix="meteo_", suffix=".jpg", delete=False) as file:
        file.write(image)
        return file.name


def richiesta_open_meteo(params: dict) -> requests.Response:
    ultimo_errore = None

    for tentativo in range(1, 6):
        try:
            response = requests.get(
                API_URL,
                params=params,
                timeout=45,
                headers={"User-Agent": "Meteo-Montagne-Paesi/1.1"},
            )

            if response.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(
                    f"HTTP {response.status_code}: {response.text[:200]}",
                    response=response,
                )

            response.raise_for_status()
            return response

        except requests.RequestException as errore:
            ultimo_errore = errore
            if tentativo < 5:
                time.sleep(tentativo * 10)

    raise RuntimeError(
        "Open-Meteo non disponibile dopo 5 tentativi. "
        f"Ultimo errore: {ultimo_errore}"
    )


def fetch_meteo_oggi() -> "previsioni.Previsioni":
    """Previsioni di oggi e domani per valli, passi e capoluoghi (una sola chiamata)."""
    response = richiesta_open_meteo(previsioni.parametri_api())
    return previsioni.parse(response.json(), datetime.now(TZ))


def _ha_dati(prev) -> bool:
    return bool(getattr(prev, "localita", None))


def _carica_media(media_endpoint: str, nome: str, stream, extra: Optional[dict] = None) -> dict:
    res = requests.post(
        media_endpoint,
        auth=(WP_USER, WP_APP_PASSWORD),
        files={"file": (nome, stream, "image/jpeg")},
        data=extra or None,
        timeout=60,
    )
    res.raise_for_status()
    return res.json()


def publish_to_wordpress(titolo: str, prev, immagine_path: str,
                         infografica: Optional[bytes] = None) -> Optional[str]:
    if not WP_USER or not WP_APP_PASSWORD:
        raise RuntimeError("Credenziali WordPress mancanti (WP_USER/WP_APP_PASSWORD).")

    media_endpoint = WP_URL.replace("/posts", "/media")
    with open(immagine_path, "rb") as f:
        media_id = _carica_media(media_endpoint, os.path.basename(immagine_path), f)["id"]

    info_url = None
    if infografica:
        try:
            giorno = prev.data.strftime("%Y-%m-%d")
            info = _carica_media(
                media_endpoint, f"meteo-valli-{giorno}.jpg", BytesIO(infografica),
                {"alt_text": f"Previsioni meteo nelle valli bergamasche e bresciane, {previsioni.data_estesa(prev.data)}"},
            )
            info_url = info.get("source_url")
            if INFOGRAFICA_IN_EVIDENZA and info.get("id"):
                media_id = info["id"]
        except (requests.RequestException, KeyError, ValueError):
            info_url = None  # l'articolo esce comunque, senza infografica

    if _ha_dati(prev):
        contenuto = previsioni.build_html(prev, info_url)
        riassunto = previsioni.sintesi(prev)
    else:
        contenuto = f"<p>Previsioni meteo per la {REGIONE}.</p>"
        riassunto = ""

    post = {
        "title": titolo,
        "status": "publish",
        "content": contenuto,
        "featured_media": media_id,
        "categories": [WP_CATEGORY_ID],
    }
    if riassunto:
        post["excerpt"] = riassunto
    res_post = requests.post(
        WP_URL,
        auth=(WP_USER, WP_APP_PASSWORD),
        json=post,
        timeout=60,
    )
    if res_post.status_code != 201:
        raise RuntimeError(f"Errore pubblicazione WP: {res_post.status_code} {res_post.text}")

    return res_post.json().get("link")


def run_job():
    global last_meteo

    if not job_lock.acquire(blocking=False):
        return

    with lock:
        status.running = True
        status.last_error = None
        status.last_post_url = None

    try:
        oggi = datetime.now(TZ)
        giorno = giorni_it[oggi.weekday()]
        mese = mesi_it[oggi.month - 1]
        oggi_data = f"{giorno} {oggi.day} {mese} {oggi.year}"
        titolo = f"Meteo Lombardia – {oggi_data}"

        prev = fetch_meteo_oggi()
        img_path = crea_immagine_con_titolo(values=date_values(oggi, REGIONE))
        info_jpg = None
        if _ha_dati(prev):
            try:
                info_jpg = previsioni.infografica(prev, FONT_PATH, FONT_REGULAR_PATH)
            except (OSError, ValueError):
                info_jpg = None

        try:
            post_url = publish_to_wordpress(titolo, prev, img_path, info_jpg)
        finally:
            try:
                if os.path.exists(img_path):
                    os.remove(img_path)
            except Exception:
                pass

        with lock:
            last_meteo = previsioni.riepilogo_pannello(prev) if _ha_dati(prev) else []
            status.last_run = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
            status.last_post_url = post_url

    except Exception as errore:
        with lock:
            status.last_error = str(errore)
            status.last_run = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    finally:
        with lock:
            status.running = False
        job_lock.release()


def run_job_async():
    threading.Thread(target=run_job, daemon=True).start()


app = FastAPI()
templates = Jinja2Templates(directory="templates")
scheduler = BackgroundScheduler(timezone="Europe/Rome")


def update_next_run():
    try:
        job = scheduler.get_job("daily_meteo")
        if job and job.next_run_time:
            with lock:
                status.next_run = job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass


@app.on_event("startup")
def on_startup():
    scheduler.add_job(
        run_job,
        CronTrigger(hour=RUN_HOUR, minute=RUN_MINUTE, timezone="Europe/Rome"),
        id="daily_meteo",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    scheduler.start()
    update_next_run()


@app.on_event("shutdown")
def on_shutdown():
    scheduler.shutdown(wait=False)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    update_next_run()
    with lock:
        s = asdict(status)
        meteo = list(last_meteo)
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "status": s, "meteo": meteo,
         "cover": cover_store.load().model_dump(), "has_upload": cover_store.has_upload()},
    )


@app.post("/run")
def run_now():
    run_job_async()
    return RedirectResponse(url="/", status_code=303)


@app.get("/health")
def health():
    with lock:
        s = asdict(status)
    return JSONResponse({"ok": True, "status": s})


async def read_cover_form(request: Request):
    length = request.headers.get("content-length")
    if length and int(length) > MAX_BYTES + 1024 * 1024:
        raise ValueError("Il caricamento supera i 15 MB consentiti.")
    async with request.form(max_files=1, max_fields=1) as form:
        settings = CoverSettings.model_validate_json(form.get("settings", "{}"))
        uploaded = form.get("image")
        data = None
        if uploaded is not None and getattr(uploaded, "filename", None):
            data = await uploaded.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("L'immagine supera i 15 MB.")
        return settings, data


def cover_error(error):
    if isinstance(error, ValidationError):
        message = "; ".join(".".join(map(str, item["loc"])) + ": " + item["msg"] for item in error.errors())
    elif isinstance(error, OSError):
        message = "Impossibile leggere o salvare la grafica: controlla il volume dati e i permessi."
    else:
        message = str(error)
    return JSONResponse({"error": message}, status_code=400)


@app.post("/cover/preview")
async def cover_preview(request: Request):
    try:
        settings, upload = await read_cover_form(request)
        data = await run_in_threadpool(cover_store.render, settings, upload, date_values(regione=REGIONE))
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except (ValueError, OSError) as error:
        return cover_error(error)


@app.get("/cover/preview")
def saved_cover_preview():
    try:
        data = cover_store.render(values=date_values(regione=REGIONE))
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except (ValueError, OSError) as error:
        return cover_error(error)


@app.post("/cover/settings")
async def save_cover_settings(request: Request):
    try:
        settings, upload = await read_cover_form(request)
        await run_in_threadpool(cover_store.save, settings, upload)
        return JSONResponse({"ok": True, "message": "Grafica salvata: sarà usata nei prossimi invii.",
                             "has_upload": cover_store.has_upload()})
    except (ValueError, OSError) as error:
        return cover_error(error)
