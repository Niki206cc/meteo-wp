from datetime import datetime
from io import BytesIO

import pytest
from PIL import Image

import previsioni as pv

DATA = datetime(2026, 11, 28, 7, 0, tzinfo=pv.datetime.now().astimezone().tzinfo)
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_R = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def localita(codes, precip=None, snow=None, tmin=1.0, tmax=8.0, psum=None, ssum=0.0, prob=0, gust=10.0,
             zero=1800, codes2=None, elevation=500):
    """Una località Open-Meteo con 48 ore (oggi + domani)."""
    codes = list(codes) + list(codes2 if codes2 is not None else [1] * 24)
    precip = list(precip or [0.0] * 24) + [0.0] * 24
    snow = list(snow or [0.0] * 24) + [0.0] * 24
    ore = [f"2026-11-28T{h:02d}:00" for h in range(24)] + [f"2026-11-29T{h:02d}:00" for h in range(24)]
    return {
        "elevation": elevation,
        "daily": {
            "time": ["2026-11-28", "2026-11-29"],
            "temperature_2m_min": [tmin, tmin + 1], "temperature_2m_max": [tmax, tmax + 1],
            "precipitation_sum": [sum(precip[:24]) if psum is None else psum, 0.0],
            "snowfall_sum": [ssum, 0.0], "precipitation_probability_max": [prob, 0],
            "wind_gusts_10m_max": [gust, 5.0],
            "sunrise": ["2026-11-28T07:37", "2026-11-29T07:38"],
            "sunset": ["2026-11-28T16:38", "2026-11-29T16:38"],
        },
        "hourly": {"time": ore, "weather_code": codes, "precipitation": precip, "snowfall": snow,
                   "freezing_level_height": [zero] * 48},
    }


def payload(**speciali):
    """Tutte le località asciutte e serene, con eventuali eccezioni per nome."""
    base = localita([0] * 24)
    return [speciali.get(nome, base) for nome, *_ in pv.LOCALITA]


def test_rovescio_notturno_trascurabile_non_diventa_pioggia():
    # Caso reale di Brescia il 28/11: codice 80 alle 2-3 di notte con 0,1 mm
    codes = [3, 3, 80, 80, 3, 3, 2, 1, 2, 2, 2, 2, 1] + [0] * 11
    precip = [0, 0, 0, 0.1] + [0] * 20
    prev = pv.parse(payload(Brescia=localita(codes, precip)), DATA)
    g = prev.get("Brescia").oggi
    assert g.tipo not in pv.PRECIPITAZIONI
    assert all(t not in pv.PRECIPITAZIONI for t in g.fasce.values())
    html = pv.build_html(prev)
    assert "rovesci" not in html and "Nessuna pioggia" not in html


def test_nebbia_solo_alle_prime_ore_non_definisce_la_giornata():
    # Caso reale di Clusone: nebbia alle 0-1, poi sereno; Open-Meteo dava 45 come codice del giorno
    prev = pv.parse(payload(Clusone=localita([45, 45] + [1] * 4 + [0] * 18)), DATA)
    g = prev.get("Clusone").oggi
    assert g.tipo == "sereno"
    assert g.fasce["Mattina"] == "sereno"


def test_nebbia_mattutina_persistente():
    codes = [45] * 12 + [2] * 12
    g = pv.parse(payload(Albino=localita(codes)), DATA).get("Albino").oggi
    assert g.fasce["Mattina"] == "nebbia"
    assert g.fasce["Pomeriggio"] == "variabile"


def test_pioggia_nel_pomeriggio_e_sintesi():
    codes = [2] * 12 + [61] * 6 + [3] * 6
    precip = [0] * 12 + [1.0] * 6 + [0] * 6
    speciali = {n: localita(codes, precip, prob=80) for n in ("Breno", "Edolo", "Darfo Boario Terme")}
    prev = pv.parse(payload(**speciali), DATA)
    g = prev.get("Breno").oggi
    assert g.fasce == {"Mattina": "variabile", "Pomeriggio": "pioggia", "Sera": "coperto"}
    s = pv.sintesi(prev)
    assert s.startswith("Piogge in Valle Camonica, soprattutto nel pomeriggio.")
    assert "Tempo asciutto in Val Seriana, Val Cavallina, Alto Sebino, Val di Scalve e Val Brembana" in s
    assert "6,0 mm (80%)" in pv.build_html(prev)


def test_neve_in_quota_zero_termico_e_vento():
    codes = [73] * 24
    snow = [0.5] * 24
    tonale = localita(codes, [0.4] * 24, snow, tmin=-6, tmax=-1, ssum=12, gust=65, zero=900, elevation=1878)
    prev = pv.parse(payload(**{"Passo del Tonale": tonale}), DATA)
    g = prev.get("Passo del Tonale").oggi
    assert g.tipo == "neve"
    s = pv.sintesi(prev)
    assert "neve al Passo del Tonale (fino a 9 cm)" in s  # 0,5 cm/h dalle 6 alle 24
    assert "raffiche di vento fino a 65 km/h al Passo del Tonale" in s
    html = pv.build_html(prev)
    assert "❄️ 9 cm" in html
    assert "Zero termico intorno ai 1.800 metri" in html  # mediana delle località in quota


def test_temporale_e_pioggia_mista_a_neve():
    assert pv.classifica_fascia([95, 95, 3], [3, 2, 0], [0, 0, 0]) == "temporale"
    assert pv.classifica_fascia([61, 71], [1, 1], [0, 0.5]) == "pioggia_neve"
    assert pv.classifica_fascia([61, 61], [0.2, 0.2], [0, 0]) == "pioviggine"


def test_html_struttura_valli_prima_e_domani():
    prev = pv.parse(payload(), DATA)
    html = pv.build_html(prev, "https://example.org/info.jpg")
    i_valli = html.index("Val Seriana, Val Cavallina")
    i_camonica = html.index("<h2>Valle Camonica</h2>")
    i_capoluoghi = html.index("<h2>Capoluoghi lombardi</h2>")
    assert i_valli < i_camonica < i_capoluoghi
    for nome in ("Clusone", "Trescore Balneario", "Lovere", "Schilpario", "Ponte di Legno", "Passo della Presolana"):
        assert nome in html
    assert "<h2>Domani</h2>" in html
    assert "alba alle 07:37" in html
    assert "https://example.org/info.jpg" in html
    assert html.startswith("<p><strong>Sabato 28 novembre 2026.</strong> Giornata asciutta nelle nostre valli, con cielo sereno.")


def test_numero_localita_errato():
    with pytest.raises(RuntimeError):
        pv.parse([localita([0] * 24)], DATA)


@pytest.mark.parametrize("tipo", list(pv.TIPI))
def test_infografica_per_ogni_tipo(tipo):
    codici = {"sereno": 0, "poco_nuvoloso": 1, "variabile": 2, "coperto": 3, "nebbia": 45,
              "pioviggine": 61, "pioggia": 61, "neve": 73, "pioggia_neve": 61, "temporale": 95}
    precip = {"pioviggine": 0.05, "pioggia": 0.5, "neve": 0.3, "pioggia_neve": 0.5, "temporale": 1}.get(tipo, 0)
    snow = 0.5 if tipo in ("neve", "pioggia_neve") else 0
    codes = [codici[tipo]] * 24
    if tipo == "pioggia_neve":
        codes = [61, 71] * 12
    loc = localita(codes, [precip] * 24, [snow] * 24)
    prev = pv.parse(payload(Clusone=loc), DATA)
    assert prev.get("Clusone").oggi.tipo == tipo
    jpg = pv.infografica(prev, FONT_B, FONT_R)
    img = Image.open(BytesIO(jpg))
    assert img.size == (1600, 900) and img.format == "JPEG"


def test_riepilogo_pannello():
    prev = pv.parse(payload(), DATA)
    r = pv.riepilogo_pannello(prev)
    assert len(r) == len(pv.LOCALITA)
    assert {"nome", "t_min", "t_max", "pioggia", "descrizione", "icona"} <= set(r[0])


def test_nebbia_mattutina_citata_nella_sintesi():
    prev = pv.parse(payload(Albino=localita([45] * 12 + [0] * 12)), DATA)
    assert "Nebbia al mattino in Val Seriana." in pv.sintesi(prev)


def test_pioggia_ovunque():
    loc = localita([61] * 24, [0.5] * 24, prob=90)
    prev = pv.parse(payload(**{n: loc for n in pv.VALLI}), DATA)
    assert pv.sintesi(prev).startswith("Piogge su tutte le nostre valli, per gran parte della giornata.")


def test_pioggia_notturna_gia_caduta_non_compare():
    # Temporale tra mezzanotte e le 3, poi coperto: alle 7 non va annunciato
    loc = localita([95] * 3 + [3] * 21, [3] * 3 + [0] * 21)
    g = pv.parse(payload(**{"Darfo Boario Terme": loc}), DATA).get("Darfo Boario Terme").oggi
    assert g.tipo == "coperto" and g.pioggia == 0
