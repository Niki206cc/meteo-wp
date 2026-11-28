from io import BytesIO
from unittest.mock import Mock

from PIL import Image

import app as application
import previsioni as pv
from test_previsioni import localita, payload


def test_job_pubblica_articolo_valli_con_infografica(tmp_path, monkeypatch):
    application.cover_store.__init__(str(tmp_path), application.IMG_DEFAULT_URL, application.FONT_PATH)
    monkeypatch.setattr(application.cover_store, "render", lambda **kw: _jpg())
    dati = payload(Breno=localita([3] * 12 + [63] * 12, [0] * 12 + [1.2] * 12, prob=90))
    monkeypatch.setattr(application.requests, "get", lambda *a, **k: Mock(status_code=200, json=lambda: dati,
                                                                         raise_for_status=lambda: None))
    monkeypatch.setattr(application, "WP_USER", "u")
    monkeypatch.setattr(application, "WP_APP_PASSWORD", "p")
    caricati, articolo = [], {}

    def post(url, **kwargs):
        r = Mock(status_code=201, raise_for_status=lambda: None)
        if "files" in kwargs:
            nome, stream, mime = kwargs["files"]["file"]
            caricati.append((nome, stream.read(), kwargs.get("data")))
            r.json.return_value = {"id": 100 + len(caricati), "source_url": f"https://x/{nome}"}
        else:
            articolo.update(kwargs["json"])
            r.json.return_value = {"link": "https://x/meteo"}
        return r

    monkeypatch.setattr(application.requests, "post", post)
    application.run_job()
    assert application.status.last_error is None, application.status.last_error
    assert len(caricati) == 2
    nome_info, info, extra = caricati[1]
    assert nome_info.startswith("meteo-valli-") and "alt_text" in extra
    assert Image.open(BytesIO(info)).size == (1600, 900)
    assert articolo["featured_media"] == 101  # copertina del pannello
    assert f"https://x/{nome_info}" in articolo["content"]
    assert "<h2>Valle Camonica</h2>" in articolo["content"]
    assert articolo["excerpt"].startswith("Piogge in Valle Camonica")
    assert articolo["title"].startswith("Meteo Lombardia – ")
    assert any(r["nome"] == "Clusone" for r in application.last_meteo)


def test_infografica_in_evidenza(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "INFOGRAFICA_IN_EVIDENZA", True)
    monkeypatch.setattr(application.cover_store, "render", lambda **kw: _jpg())
    dati = payload()
    monkeypatch.setattr(application.requests, "get", lambda *a, **k: Mock(status_code=200, json=lambda: dati,
                                                                         raise_for_status=lambda: None))
    monkeypatch.setattr(application, "WP_USER", "u")
    monkeypatch.setattr(application, "WP_APP_PASSWORD", "p")
    articolo = {}

    def post(url, **kwargs):
        r = Mock(status_code=201, raise_for_status=lambda: None)
        if "files" in kwargs:
            r.json.return_value = {"id": 7 if kwargs["files"]["file"][0].startswith("meteo-valli") else 6,
                                   "source_url": "https://x/i.jpg"}
        else:
            articolo.update(kwargs["json"])
            r.json.return_value = {"link": "https://x/meteo"}
        return r

    monkeypatch.setattr(application.requests, "post", post)
    application.run_job()
    assert application.status.last_error is None
    assert articolo["featured_media"] == 7


def test_errore_caricamento_infografica_non_blocca_articolo(monkeypatch):
    monkeypatch.setattr(application.cover_store, "render", lambda **kw: _jpg())
    dati = payload()
    monkeypatch.setattr(application.requests, "get", lambda *a, **k: Mock(status_code=200, json=lambda: dati,
                                                                         raise_for_status=lambda: None))
    monkeypatch.setattr(application, "WP_USER", "u")
    monkeypatch.setattr(application, "WP_APP_PASSWORD", "p")
    articolo = {}

    def post(url, **kwargs):
        r = Mock(status_code=201)
        if "files" in kwargs:
            if kwargs["files"]["file"][0].startswith("meteo-valli"):
                raise application.requests.ConnectionError("upload fallito")
            r.raise_for_status = lambda: None
            r.json.return_value = {"id": 5}
        else:
            articolo.update(kwargs["json"])
            r.json.return_value = {"link": "https://x/meteo"}
        return r

    monkeypatch.setattr(application.requests, "post", post)
    application.run_job()
    assert application.status.last_error is None
    assert articolo["featured_media"] == 5 and "<img" not in articolo["content"]


def _jpg():
    out = BytesIO()
    Image.new("RGB", (1600, 900), "#335577").save(out, format="JPEG")
    return out.getvalue()
