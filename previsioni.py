"""Previsioni per le valli di Montagne & Paesi: dati Open-Meteo, testo HTML e infografica.

Il codice meteo "giornaliero" di Open-Meteo è l'evento peggiore previsto anche per una
sola ora: per questo le descrizioni si calcolano dai dati orari, fascia per fascia
(mattina, pomeriggio, sera), e la pioggia si dichiara solo se i millimetri ci sono davvero.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from statistics import median
from typing import Dict, List, Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

GIORNI = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
        "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]

# (nome, zona, latitudine, longitudine)
LOCALITA: List[tuple] = [
    ("Clusone", "Alta Val Seriana", 45.8876, 9.9497),
    ("Albino", "Bassa Val Seriana", 45.7604, 9.7966),
    ("Trescore Balneario", "Val Cavallina", 45.6935, 9.8436),
    ("Lovere", "Alto Sebino", 45.8125, 10.0694),
    ("Schilpario", "Val di Scalve", 46.0089, 10.1557),
    ("San Pellegrino Terme", "Val Brembana", 45.8368, 9.6673),
    ("Darfo Boario Terme", "Bassa Valle Camonica", 45.8800, 10.1800),
    ("Breno", "Media Valle Camonica", 45.9568, 10.3036),
    ("Edolo", "Alta Valle Camonica", 46.1786, 10.3330),
    ("Ponte di Legno", "Alta Valle Camonica", 46.2596, 10.5094),
    ("Passo della Presolana", "1.297 m", 45.9446, 10.0700),
    ("Passo del Tonale", "1.883 m", 46.2590, 10.5850),
    ("Bergamo", "Capoluogo", 45.6983, 9.6773),
    ("Brescia", "Capoluogo", 45.5416, 10.2118),
    ("Sondrio", "Capoluogo", 46.1699, 9.8787),
    ("Milano", "Capoluogo", 45.4642, 9.1900),
    ("Mantova", "Capoluogo", 45.1564, 10.7914),
]

GRUPPI = [
    ("Val Seriana, Val Cavallina, Sebino e valli bergamasche",
     ["Clusone", "Albino", "Trescore Balneario", "Lovere", "Schilpario", "San Pellegrino Terme"]),
    ("Valle Camonica", ["Darfo Boario Terme", "Breno", "Edolo", "Ponte di Legno"]),
    ("In quota", ["Passo della Presolana", "Passo del Tonale"]),
    ("Capoluoghi lombardi", ["Bergamo", "Brescia", "Sondrio", "Milano", "Mantova"]),
]

# Località delle nostre valli (servono per la sintesi e per l'infografica)
VALLI = GRUPPI[0][1] + GRUPPI[1][1]

# Per la riga "Domani"
DOMANI = [
    ("Val Seriana", "Clusone"), ("Val Cavallina", "Trescore Balneario"),
    ("Valle Camonica", "Breno"), ("Alta Valle", "Ponte di Legno"),
    ("Bergamo", "Bergamo"), ("Brescia", "Brescia"),
]

FASCE = [("Mattina", 6, 12), ("Pomeriggio", 12, 18), ("Sera", 18, 24)]

API_PARAMS = {
    "daily": ",".join([
        "temperature_2m_max", "temperature_2m_min", "precipitation_sum", "snowfall_sum",
        "precipitation_probability_max", "wind_gusts_10m_max", "sunrise", "sunset",
    ]),
    "hourly": "weather_code,precipitation,snowfall,freezing_level_height",
    "timezone": "Europe/Rome",
    "forecast_days": 2,
}

# tipo -> (emoji, descrizione breve, icona PNG per il pannello)
TIPI: Dict[str, tuple] = {
    "sereno": ("☀️", "sereno", "https://img.icons8.com/color/48/000000/sun.png"),
    "poco_nuvoloso": ("🌤️", "poco nuvoloso", "https://img.icons8.com/color/48/000000/partly-cloudy-day.png"),
    "variabile": ("⛅", "variabile", "https://img.icons8.com/color/48/000000/cloud.png"),
    "coperto": ("☁️", "coperto", "https://img.icons8.com/color/48/000000/clouds.png"),
    "nebbia": ("🌫️", "nebbia", "https://img.icons8.com/color/48/000000/fog-day.png"),
    "pioviggine": ("🌦️", "deboli piogge", "https://img.icons8.com/color/48/000000/light-rain.png"),
    "pioggia": ("🌧️", "pioggia", "https://img.icons8.com/color/48/000000/rain.png"),
    "neve": ("❄️", "neve", "https://img.icons8.com/color/48/000000/snow.png"),
    "pioggia_neve": ("🌨️", "pioggia e neve", "https://img.icons8.com/color/48/000000/sleet.png"),
    "temporale": ("⛈️", "temporali", "https://img.icons8.com/color/48/000000/storm.png"),
}
SERENO_NOTTE = "🌙"

NEVE_CODES = {71, 73, 75, 77, 85, 86}
TEMPORALE_CODES = {95, 96, 99}
NEBBIA_CODES = {45, 48}
PRECIP_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82} | NEVE_CODES | TEMPORALE_CODES
PRECIPITAZIONI = {"pioviggine", "pioggia", "neve", "pioggia_neve", "temporale"}


@dataclass
class Giorno:
    t_min: float
    t_max: float
    pioggia: float
    neve: float
    prob: int
    raffiche: float
    fasce: Dict[str, str]
    tipo: str
    alba: str = ""
    tramonto: str = ""
    zero_termico: Optional[int] = None


@dataclass
class Localita:
    nome: str
    zona: str
    quota: Optional[int]
    oggi: Giorno
    domani: Giorno


@dataclass
class Previsioni:
    data: datetime
    localita: List[Localita] = field(default_factory=list)

    def get(self, nome: str) -> Optional[Localita]:
        return next((l for l in self.localita if l.nome == nome), None)


# ---------------------------------------------------------------- classificazione

def classifica_fascia(codes: Sequence[int], precip: Sequence[float], snow: Sequence[float]) -> str:
    """Tipo di tempo per una fascia oraria, coerente con i millimetri previsti."""
    codes = [int(c) for c in codes if c is not None]
    totale = sum(p or 0 for p in precip)
    neve_cm = sum(s or 0 for s in snow)
    if not codes:
        return "variabile"
    if totale >= 0.3:
        if any(c in TEMPORALE_CODES for c in codes) and totale >= 1:
            return "temporale"
        ha_neve = neve_cm >= 0.2 or any(c in NEVE_CODES for c in codes)
        ha_pioggia = any(c in PRECIP_CODES - NEVE_CODES for c in codes)
        if ha_neve and ha_pioggia:
            return "pioggia_neve"
        if ha_neve:
            return "neve"
        return "pioggia" if totale >= 1.5 else "pioviggine"
    if sum(1 for c in codes if c in NEBBIA_CODES) >= max(2, len(codes) // 2):
        return "nebbia"
    # Cielo: le ore con piovaschi trascurabili contano come coperte
    cielo = [min(c, 3) if c <= 3 else 3 for c in codes if c not in NEBBIA_CODES] or [3]
    media = sum(cielo) / len(cielo)
    if media <= 0.5:
        return "sereno"
    if media <= 1.4:
        return "poco_nuvoloso"
    if media <= 2.3:
        return "variabile"
    return "coperto"


def _ore_del_giorno(hourly: dict, giorno: str) -> List[int]:
    return [i for i, t in enumerate(hourly.get("time", [])) if str(t).startswith(giorno)]


def _giorno(dati: dict, indice: int) -> Giorno:
    daily = dati["daily"]
    hourly = dati.get("hourly", {})
    data = daily["time"][indice]
    ore = _ore_del_giorno(hourly, data)

    def serie(nome):
        valori = hourly.get(nome, [])
        return [valori[i] if i < len(valori) else None for i in ore]

    codes, precip, snow, zero = serie("weather_code"), serie("precipitation"), serie("snowfall"), serie("freezing_level_height")
    fasce = {}
    for nome, da, a in FASCE:
        sel = [k for k, i in enumerate(ore) if da <= int(hourly["time"][i][11:13]) < a]
        fasce[nome] = classifica_fascia([codes[k] for k in sel], [precip[k] for k in sel], [snow[k] for k in sel])
    diurne = [k for k, i in enumerate(ore) if 6 <= int(hourly["time"][i][11:13]) < 24]
    tipo = classifica_fascia([codes[k] for k in diurne], [precip[k] for k in diurne], [snow[k] for k in diurne])
    zt = [z for k, z in enumerate(zero) if z is not None and 9 <= int(hourly["time"][ore[k]][11:13]) <= 15]

    def num(nome, default=0.0):
        try:
            v = daily[nome][indice]
            return float(v) if v is not None else default
        except (KeyError, IndexError, TypeError, ValueError):
            return default

    # Pioggia e neve sulle stesse ore delle descrizioni (6-24): l'articolo esce alle 7
    if diurne and any(precip[k] is not None for k in diurne):
        pioggia = sum(precip[k] or 0 for k in diurne)
        neve = sum(snow[k] or 0 for k in diurne)
    else:
        pioggia, neve = num("precipitation_sum"), num("snowfall_sum")

    return Giorno(
        t_min=num("temperature_2m_min"), t_max=num("temperature_2m_max"),
        pioggia=round(pioggia, 1), neve=round(neve, 1),
        prob=int(num("precipitation_probability_max")), raffiche=num("wind_gusts_10m_max"),
        fasce=fasce, tipo=tipo,
        alba=str((daily.get("sunrise") or [""] * 2)[indice])[11:16],
        tramonto=str((daily.get("sunset") or [""] * 2)[indice])[11:16],
        zero_termico=int(round(median(zt), -2)) if zt else None,
    )


def parse(payload, data: datetime) -> Previsioni:
    risultati = payload if isinstance(payload, list) else [payload]
    if len(risultati) != len(LOCALITA):
        raise RuntimeError(f"Open-Meteo ha restituito {len(risultati)} località invece di {len(LOCALITA)}.")
    prev = Previsioni(data=data)
    for (nome, zona, _, _), dati in zip(LOCALITA, risultati):
        try:
            oggi = _giorno(dati, 0)
            domani = _giorno(dati, 1)
        except (KeyError, IndexError, TypeError, ValueError) as errore:
            raise RuntimeError(f"Dati meteo non validi per {nome}: {errore}") from errore
        quota = dati.get("elevation")
        prev.localita.append(Localita(nome, zona, int(quota) if quota is not None else None, oggi, domani))
    return prev


def parametri_api() -> dict:
    p = dict(API_PARAMS)
    p["latitude"] = ",".join(str(l[2]) for l in LOCALITA)
    p["longitude"] = ",".join(str(l[3]) for l in LOCALITA)
    return p


# ---------------------------------------------------------------- testo

def data_estesa(d: datetime) -> str:
    return f"{GIORNI[d.weekday()]} {d.day} {MESI[d.month - 1]} {d.year}"


def _t(v: float) -> str:
    return f"{round(v):d}°"


def _mm(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def _elenco(nomi: List[str]) -> str:
    if len(nomi) <= 1:
        return "".join(nomi)
    return ", ".join(nomi[:-1]) + " e " + nomi[-1]


def emoji(tipo: str, fascia: str = "") -> str:
    if fascia == "Sera" and tipo in ("sereno", "poco_nuvoloso"):
        return SERENO_NOTTE
    return TIPI[tipo][0]


AREA = {
    "Clusone": "Val Seriana", "Albino": "Val Seriana", "Trescore Balneario": "Val Cavallina",
    "Lovere": "Alto Sebino", "Schilpario": "Val di Scalve", "San Pellegrino Terme": "Val Brembana",
    "Darfo Boario Terme": "Valle Camonica", "Breno": "Valle Camonica", "Edolo": "Valle Camonica",
    "Ponte di Legno": "Valle Camonica",
}
CIELO = {
    "sereno": "cielo sereno",
    "poco_nuvoloso": "cielo poco nuvoloso",
    "variabile": "cielo variabile, tra sole e nubi",
    "coperto": "cielo in prevalenza nuvoloso",
    "nebbia": "nebbie e foschie nei fondovalle",
}
PRECIP_NOME = {"neve": "nevicate", "pioggia_neve": "pioggia mista a neve", "temporale": "temporali",
               "pioviggine": "deboli piogge", "pioggia": "piogge"}
QUANDO = {"Mattina": "in mattinata", "Pomeriggio": "nel pomeriggio", "Sera": "in serata"}


def _a(nome: str) -> str:
    return ("al " if nome.startswith("Passo") else "a ") + nome


def _aree(locs: List[Localita]) -> List[str]:
    out = []
    for l in locs:
        area = AREA.get(l.nome, l.nome)
        if area not in out:
            out.append(area)
    return out


def _quando(locs: List[Localita]) -> str:
    conta = Counter(f for l in locs for f, t in l.oggi.fasce.items() if t in PRECIPITAZIONI)
    if not conta:
        return ""
    fasce = [f for f, _, _ in FASCE if conta.get(f, 0) >= max(1, len(locs) / 2)] or [conta.most_common(1)[0][0]]
    if len(fasce) == 3:
        return "per gran parte della giornata"
    return ("soprattutto " if len(fasce) == 1 else "") + _elenco([QUANDO[f] for f in fasce])


def sintesi(prev: Previsioni) -> str:
    """Due o tre frasi sul tempo nelle nostre valli: usate come apertura e come riassunto."""
    valli = [prev.get(n) for n in VALLI if prev.get(n)]
    if not valli:
        return ""
    frasi = []
    bagnate = [l for l in valli if l.oggi.tipo in PRECIPITAZIONI]
    asciutte = [l for l in valli if l not in bagnate]
    if bagnate:
        tipo = Counter(l.oggi.tipo for l in bagnate).most_common(1)[0][0]
        if len(bagnate) == len(valli):
            dove = "su tutte le nostre valli"
        else:
            dove = "in " + _elenco(_aree(bagnate))
        quando = _quando(bagnate)
        frasi.append(f"{PRECIP_NOME[tipo].capitalize()} {dove}" + (f", {quando}" if quando else "") + ".")
        if asciutte:
            aree_asciutte = [a for a in _aree(asciutte) if a not in _aree(bagnate)]
            cielo = Counter(l.oggi.tipo for l in asciutte).most_common(1)[0][0]
            if aree_asciutte:
                frasi.append(f"Tempo asciutto in {_elenco(aree_asciutte)}, con {CIELO[cielo]}.")
    else:
        cielo = Counter(l.oggi.tipo for l in valli).most_common(1)[0][0]
        frasi.append(f"Giornata asciutta nelle nostre valli, con {CIELO[cielo]}.")
        nebbiose = [l for l in valli if l.oggi.fasce["Mattina"] == "nebbia"]
        if nebbiose and cielo != "nebbia":
            frasi.append(f"Nebbia al mattino in {_elenco(_aree(nebbiose))}.")

    clusone, breno = prev.get("Clusone"), prev.get("Breno")
    temp = []
    if clusone:
        temp.append(f"a Clusone tra {_t(clusone.oggi.t_min)} e {_t(clusone.oggi.t_max)}")
    if breno:
        temp.append(f"a Breno tra {_t(breno.oggi.t_min)} e {_t(breno.oggi.t_max)}")
    if temp:
        frasi.append("Temperature " + _elenco(temp) + ".")

    extra = []
    zt = [l.oggi.zero_termico for l in valli if l.oggi.zero_termico]
    if zt:
        extra.append(f"zero termico intorno ai {int(round(median(zt), -2)):,} metri".replace(",", "."))
    nevose = [l for l in prev.localita if l.oggi.neve >= 1]
    if nevose:
        top = max(nevose, key=lambda l: l.oggi.neve)
        extra.append(f"neve {_elenco([_a(l.nome) for l in nevose])} (fino a {top.oggi.neve:.0f} cm)")
    ventose = [l for l in prev.localita if l.oggi.raffiche >= 50]
    if ventose:
        top = max(ventose, key=lambda l: l.oggi.raffiche)
        extra.append(f"raffiche di vento fino a {top.oggi.raffiche:.0f} km/h {_a(top.nome)}")
    if extra:
        testo = "; ".join(extra)
        frasi.append(testo[0].upper() + testo[1:] + ".")
    return " ".join(frasi)


def _cella_pioggia(g: Giorno) -> str:
    if g.neve >= 0.5:
        return f"❄️ {g.neve:.0f} cm"
    if g.pioggia >= 0.5:
        return f"{_mm(g.pioggia)} mm" + (f" ({g.prob}%)" if g.prob else "")
    if g.prob >= 30:
        return f"— ({g.prob}%)"
    return "—"


STILE_TABELLA = "width:100%;border-collapse:collapse;font-size:15px"
STILE_TH = "text-align:left;padding:6px 8px;border-bottom:2px solid #d0d7de;background:#f3f6f9"
STILE_TD = "padding:6px 8px;border-bottom:1px solid #e5e9ee;vertical-align:middle"
STILE_CENTRO = STILE_TD + ";text-align:center;font-size:20px"


def _tabella(locs: List[Localita], con_quota: bool = False) -> str:
    righe = []
    for l in locs:
        g = l.oggi
        nome = f"<strong>{l.nome}</strong><br><small>{l.zona}</small>"
        celle = "".join(
            f"<td style=\"{STILE_CENTRO}\" title=\"{TIPI[g.fasce[f]][1]}\">{emoji(g.fasce[f], f)}</td>"
            for f, _, _ in FASCE
        )
        righe.append(
            f"<tr><td style=\"{STILE_TD}\">{nome}</td>{celle}"
            f"<td style=\"{STILE_TD};white-space:nowrap\">{_t(g.t_min)} / <strong>{_t(g.t_max)}</strong></td>"
            f"<td style=\"{STILE_TD};white-space:nowrap\">{_cella_pioggia(g)}</td></tr>"
        )
    intest = "".join(f"<th style=\"{STILE_TH};text-align:center\">{f}</th>" for f, _, _ in FASCE)
    return (
        f"<figure class=\"wp-block-table\"><table style=\"{STILE_TABELLA}\"><thead><tr>"
        f"<th style=\"{STILE_TH}\">Località</th>{intest}<th style=\"{STILE_TH}\">Min / Max</th>"
        f"<th style=\"{STILE_TH}\">Pioggia</th></tr></thead><tbody>{''.join(righe)}</tbody></table></figure>\n"
    )


def build_html(prev: Previsioni, immagine_url: Optional[str] = None) -> str:
    oggi_data = data_estesa(prev.data)
    html = f"<p><strong>{oggi_data}.</strong> {sintesi(prev)}</p>\n"
    if immagine_url:
        html += (f"<figure class=\"wp-block-image size-large\"><img src=\"{immagine_url}\" "
                 f"alt=\"Previsioni meteo nelle valli bergamasche e bresciane, {oggi_data}\"/></figure>\n")
    for titolo, nomi in GRUPPI:
        locs = [prev.get(n) for n in nomi if prev.get(n)]
        if not locs:
            continue
        html += f"<h2>{titolo}</h2>\n"
        if titolo == "In quota":
            zt = [l.oggi.zero_termico for l in locs if l.oggi.zero_termico]
            if zt:
                html += (f"<p>Zero termico intorno ai {int(round(median(zt), -2)):,} metri".replace(",", ".")
                         + " nelle ore centrali.</p>\n")
        html += _tabella(locs)

    clusone = prev.get("Clusone")
    if clusone and clusone.oggi.alba:
        html += f"<p>☀️ Sole a Clusone: alba alle {clusone.oggi.alba}, tramonto alle {clusone.oggi.tramonto}.</p>\n"

    domani = [(etichetta, prev.get(n)) for etichetta, n in DOMANI if prev.get(n)]
    if domani:
        html += "<h2>Domani</h2>\n<ul>\n"
        for etichetta, l in domani:
            g = l.domani
            html += (f"<li><strong>{etichetta}:</strong> {emoji(g.tipo)} {TIPI[g.tipo][1]}, "
                     f"{_t(g.t_min)} / {_t(g.t_max)}"
                     + (f", {_mm(g.pioggia)} mm" if g.pioggia >= 0.5 else "")
                     + (f", neve {g.neve:.0f} cm" if g.neve >= 0.5 else "")
                     + "</li>\n")
        html += "</ul>\n"
    html += "<p><small>Fasce orarie: mattina 6–12, pomeriggio 12–18, sera 18–24. Dati: Open-Meteo.</small></p>\n"
    return html


def riepilogo_pannello(prev: Previsioni) -> List[dict]:
    """Dati compatti per il pannello web del bot."""
    out = []
    for l in prev.localita:
        g = l.oggi
        out.append({"nome": l.nome, "t_min": g.t_min, "t_max": g.t_max, "pioggia": g.pioggia,
                    "descrizione": " / ".join(TIPI[g.fasce[f]][1] for f, _, _ in FASCE),
                    "icona": TIPI[g.tipo][2]})
    return out


# ---------------------------------------------------------------- infografica

COLORI = {"sfondo_alto": (22, 74, 120), "sfondo_basso": (90, 150, 196), "card": (255, 255, 255),
          "testo": (24, 32, 44), "grigio": (96, 108, 122), "freddo": (40, 110, 200), "caldo": (205, 70, 40)}


def _font(path: str, size: int):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def _nuvola(d: ImageDraw.ImageDraw, cx, cy, s, colore=(176, 186, 198)):
    d.ellipse([cx - s * 0.55, cy - s * 0.05, cx - s * 0.05, cy + s * 0.4], fill=colore)
    d.ellipse([cx - s * 0.3, cy - s * 0.35, cx + s * 0.25, cy + s * 0.3], fill=colore)
    d.ellipse([cx + 0.0 * s, cy - s * 0.15, cx + s * 0.5, cy + s * 0.4], fill=colore)
    d.rectangle([cx - s * 0.35, cy + s * 0.1, cx + s * 0.3, cy + s * 0.4], fill=colore)


def _sole(d, cx, cy, r):
    giallo = (247, 190, 30)
    for k in range(8):
        a = k * math.pi / 4
        d.line([cx + math.cos(a) * r * 1.25, cy + math.sin(a) * r * 1.25,
                cx + math.cos(a) * r * 1.65, cy + math.sin(a) * r * 1.65], fill=giallo, width=max(2, int(r / 5)))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=giallo)


def disegna_icona(d: ImageDraw.ImageDraw, tipo: str, cx: float, cy: float, s: float):
    blu = (60, 120, 220)
    if tipo == "sereno":
        _sole(d, cx, cy, s * 0.32)
    elif tipo in ("poco_nuvoloso", "variabile"):
        _sole(d, cx - s * 0.15, cy - s * 0.15, s * (0.26 if tipo == "poco_nuvoloso" else 0.22))
        _nuvola(d, cx + s * 0.1, cy + s * 0.08, s * (0.6 if tipo == "poco_nuvoloso" else 0.8), (205, 212, 222))
    elif tipo == "nebbia":
        for k in range(4):
            y = cy - s * 0.3 + k * s * 0.2
            d.rounded_rectangle([cx - s * 0.45, y, cx + s * 0.45, y + s * 0.08], radius=4, fill=(170, 178, 188))
    else:
        scura = tipo in ("pioggia", "temporale", "pioggia_neve")
        _nuvola(d, cx, cy - s * 0.15, s * 0.85, (140, 150, 165) if scura else (176, 186, 198))
        if tipo in ("pioviggine", "pioggia", "pioggia_neve"):
            n = 2 if tipo == "pioviggine" else 3
            for k in range(n):
                x = cx - s * 0.25 + k * s * 0.25
                d.line([x, cy + s * 0.25, x - s * 0.08, cy + s * 0.45], fill=blu, width=max(3, int(s / 18)))
        if tipo in ("neve", "pioggia_neve"):
            xs = [cx + s * 0.25] if tipo == "pioggia_neve" else [cx - s * 0.25, cx, cx + s * 0.25]
            for x in xs:
                r = s * 0.06
                d.ellipse([x - r, cy + s * 0.32 - r, x + r, cy + s * 0.32 + r], fill=(120, 170, 235))
        if tipo == "temporale":
            p = [(cx + s * 0.05, cy + s * 0.15), (cx - s * 0.12, cy + s * 0.4), (cx + 0.0, cy + s * 0.4),
                 (cx - s * 0.1, cy + s * 0.62), (cx + s * 0.16, cy + s * 0.3), (cx + s * 0.03, cy + s * 0.3)]
            d.polygon(p, fill=(247, 190, 30))


def infografica(prev: Previsioni, font_bold: str, font_regular: str) -> bytes:
    W, H = 1600, 900
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    a, b = COLORI["sfondo_alto"], COLORI["sfondo_basso"]
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))

    f_tit, f_sub = _font(font_bold, 54), _font(font_regular, 30)
    f_nome, f_zona, f_temp, f_info = _font(font_bold, 30), _font(font_regular, 20), _font(font_bold, 34), _font(font_regular, 22)
    d.text((60, 40), "Meteo nelle nostre valli", font=f_tit, fill=(255, 255, 255))
    d.text((60, 108), data_estesa(prev.data), font=f_sub, fill=(220, 234, 248))
    d.text((W - 60, 108), "montagneepaesi.com", font=f_sub, fill=(220, 234, 248), anchor="ra")

    nomi = VALLI + ["Passo della Presolana", "Passo del Tonale"]
    locs = [prev.get(n) for n in nomi if prev.get(n)]
    cols, rows = 4, 3
    x0, y0, gap = 60, 170, 20
    cw = (W - 2 * x0 - gap * (cols - 1)) / cols
    ch = (H - y0 - 50 - gap * (rows - 1)) / rows
    for k, l in enumerate(locs[: cols * rows]):
        cx0 = x0 + (k % cols) * (cw + gap)
        cy0 = y0 + (k // cols) * (ch + gap)
        d.rounded_rectangle([cx0, cy0, cx0 + cw, cy0 + ch], radius=18, fill=COLORI["card"])
        nome = l.nome if d.textlength(l.nome, font=f_nome) < cw - 40 else l.nome.replace("Passo della ", "P. ").replace("Passo del ", "P. ").replace(" Balneario", "").replace(" Terme", "")
        d.text((cx0 + 22, cy0 + 16), nome, font=f_nome, fill=COLORI["testo"])
        d.text((cx0 + 22, cy0 + 54), l.zona, font=f_zona, fill=COLORI["grigio"])
        disegna_icona(d, l.oggi.tipo, cx0 + 80, cy0 + ch - 78, 100)
        d.text((cx0 + cw - 22, cy0 + 88), f"{_t(l.oggi.t_max)}", font=f_temp, fill=COLORI["caldo"], anchor="ra")
        d.text((cx0 + cw - 22, cy0 + 128), f"{_t(l.oggi.t_min)}", font=f_temp, fill=COLORI["freddo"], anchor="ra")
        info = TIPI[l.oggi.tipo][1]
        if l.oggi.neve >= 0.5:
            info = f"neve {l.oggi.neve:.0f} cm"
        elif l.oggi.pioggia >= 0.5:
            info = f"{TIPI[l.oggi.tipo][1]} {l.oggi.pioggia:.0f} mm"
        d.text((cx0 + cw - 22, cy0 + ch - 16), info, font=f_info, fill=COLORI["grigio"], anchor="rs")
    d.text((60, H - 20), "Dati Open-Meteo · minime in blu, massime in rosso", font=f_zona, fill=(220, 234, 248), anchor="ls")

    out = BytesIO()
    img.save(out, format="JPEG", quality=88, optimize=True)
    return out.getvalue()
