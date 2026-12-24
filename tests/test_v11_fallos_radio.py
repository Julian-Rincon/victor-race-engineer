"""Fallos de la radio directa encontrados en la revisión.

Cada prueba reproduce uno: fallaba antes del arreglo.
"""
from __future__ import annotations

import json
import itertools
import re

import pytest

import victor_radio as radio


# ─── 8. Tiempos que caen en el minuto justo ──────────────────────────────────

@pytest.mark.parametrize("ms, dicho", [
    (59_960, "un minuto clavado"),
    (60_040, "un minuto clavado"),
    (119_960, "dos minutos clavados"),
    (60_400, "un minuto y cuatro décimas"),
    (120_100, "dos minutos y una décima"),
])
def test_tiempo_en_el_minuto_justo_dice_el_minuto(ms, dicho):
    assert radio.tiempo(ms) == dicho


# ─── 9. Concordancia y presupuesto en TODAS las plantillas ───────────────────

_MAL_DICHO = (
    r"\bquedan (una vuelta|menos de una|un litro|uno)\b",
    r"\bqueda (dos|tres|cuatro|cinco)\b",
    r"\buno (litros?|vueltas?|segundos?)\b",
    r"\bun uno\b",
    r"\b(golpe|daño|toque|fuerte) (izquierda|derecha|centro)\b",
    r"\bgolpe a (delante|detrás)\b",
    r"\b(a|bajas) puesto\b",
    r"\b(vas|terminas) puesto\b",
    r"\b(tienes|quedan?) un litros\b",
    r"\ba el\b",
    r"[.!?] [a-záéíóúñ]",                # minúscula tras punto
)


def _bien_dicho(texto, tipo):
    assert texto and texto.strip()
    assert radio.palabras(texto) <= radio.PRESUPUESTO[tipo], f"{tipo}: {texto!r}"
    assert not any(c.isdigit() for c in texto), f"cifras sin decir: {texto!r}"
    for patron in _MAL_DICHO:
        assert not re.search(patron, texto.lower() if "[.!?]" not in patron else texto), \
            f"mal dicho ({patron}): {texto!r}"


def _todas_las_variantes(clave, **datos):
    m = radio.Memoria()
    return {m.frase(clave, **datos) for _ in radio.FRASES[clave]}


def test_frases_de_combustible_con_todas_las_cantidades():
    m = radio.Memoria()
    cantidades = [x / 10 for x in range(1, 41)] + list(range(4, 60))
    for tengo, faltan in itertools.product(cantidades, [None, 0.4, 1, 2, 3, 4, 8, 21, 31, 40, 55]):
        for _ in range(2):                                # las dos variantes
            m.reset()
            a = radio.aviso_combustible(m, tengo, faltan, ahora=0)
            if a:
                _bien_dicho(a.texto, "critico" if a.importancia == radio.CRITICO else "aviso")
    for v in [0.0, 0.5] + list(range(1, 100)):
        for texto in _todas_las_variantes("combustible_no_llega", n=radio.vueltas(v)):
            _bien_dicho(texto, "aviso")
        # «combustible_bajo» solo suena con 1 a 3 vueltas (arriba se mide el
        # presupuesto); la concordancia se comprueba con cualquier cantidad.
        for texto in _todas_las_variantes("combustible_bajo", n=radio.vueltas(v)):
            assert not any(re.search(p, texto.lower()) for p in _MAL_DICHO[:2]), texto


@pytest.mark.parametrize("pct", range(1, 11))
def test_frase_de_ahorro_con_cada_porcentaje(pct):
    faltan = 100.0
    tengo = faltan - pct + 0.001                          # ceil(...) == pct
    for _ in range(2):
        a = radio.aviso_combustible(radio.Memoria(), tengo, faltan, ahora=0)
        _bien_dicho(a.texto, "aviso")
    f = _foto(vueltas_comb=tengo, restantes=faltan)
    for kind in ("fuel", "pit"):
        _bien_dicho(radio.responder(kind, f).texto, "respuesta")
    _bien_dicho(radio.briefing({}, tengo, faltan), "resumen")
    if pct == 1:
        assert "uno por ciento" in radio.responder("fuel", f).texto


def test_frases_de_dano_en_cada_zona():
    for zona, veredicto, choque, variante in itertools.product(
            radio.ZONAS_DANO, ("box", "seguir", "leve"), (True, False), (0, 1, 2)):
        m = radio.Memoria()
        for _ in range(variante):
            radio.aviso_dano(m, zona, veredicto, choque=True)
            m.reset()
        a = radio.aviso_dano(m, zona, veredicto, choque=choque)
        _bien_dicho(a.texto, "critico" if veredicto == "box" else "aviso")


@pytest.mark.parametrize("zona, dicho", [
    ("izquierda", "a la izquierda"), ("derecha", "a la derecha"), ("delante", "delante"),
    ("detrás", "detrás"), ("centro", "en el centro"),
])
def test_golpe_dice_la_zona_como_en_castellano(zona, dicho):
    a = radio.aviso_dano(radio.Memoria(), zona, "seguir", choque=True)
    assert f"Golpe {dicho}." in a.texto


@pytest.mark.parametrize("pos", range(1, 65))
def test_puestos_en_cada_posicion(pos):
    for texto in _todas_las_variantes("puestos", **radio.dicho_puesto(pos)):
        _bien_dicho(texto, "aviso")
    f = _foto(posicion=pos, coches=64)
    for kind in ("pos", "status"):
        r = radio.responder(kind, f)
        _bien_dicho(r.texto, "respuesta")
        _bien_dicho(r.detalle, "resumen")
    _bien_dicho(radio.debrief(pos), "resumen")
    for a in radio.fin_de_vuelta(
            sesion=2, vuelta=2, tiempo_ms=102_600, mejor_previo_ms=102_000, mejor_ms=102_000,
            posicion=pos, posicion_dicha=pos + 1, rivales=[], deltas=None, deltas_previos=None,
            tiempos=[], nivel="normal", cada=3):
        _bien_dicho(a.texto, "vuelta")


def test_bajas_al_puesto_once():
    assert radio.dicho_puesto(11)["a"] == "al puesto once"
    assert radio.dicho_puesto(2)["a"] == "a segundo"
    assert "Bajas al puesto once." in _todas_las_variantes("puestos", **radio.dicho_puesto(11))


def test_frases_de_gomas_bloqueo_y_proyeccion():
    sujetos = list(radio._RUEDA_GOMA) + list(radio._GRUPOS.values())
    for sujeto, estado in itertools.product(sujetos, ("calientes", "frias")):
        clave = "gomas_calientes" if estado == "calientes" else "gomas_frias"
        for texto in _todas_las_variantes(clave, sujeto=radio._con_estado(estado, sujeto)):
            _bien_dicho(texto, "aviso")
    for sujeto in sujetos:
        for texto in _todas_las_variantes("gomas_limite", sujeto=sujeto):
            _bien_dicho(texto, "critico")
    for rueda in radio.RUEDAS:
        for texto in _todas_las_variantes("bloqueo", rueda=rueda):
            _bien_dicho(texto, "aviso")
    for clave, s in itertools.product(("proy_mejor", "proy_peor"),
                                      [x / 20 for x in range(1, 200)] + list(range(10, 100))):
        for texto in _todas_las_variantes(clave, n=radio.diferencia(s)):
            _bien_dicho(texto, "aviso")


def _foto(**kw):
    base = dict(posicion=4, coches=11, sesion=2, delante=radio.Rival("Torres", 0.8, -0.3, True),
                detras=radio.Rival("Perez", 2.4, 0.0, False), litros=12.0, vueltas_comb=8.4,
                consumo=2.7, restantes=None, temps=(85, 85, 99, 98), rango=(75, 95),
                desgaste=96.0, danos=(0, 0, 0, 0, 0), deltas=[0, 320, 40])
    base.update(kw)
    return radio.Foto(**base)


KINDS = ("fuel", "gap", "pos", "tyres", "damage", "pit", "sector", "status", "setup", "free")


@pytest.mark.parametrize("litros", [1.0, 2.0, 21.0, 31.0, 100.0, 101.0])
def test_litros_concuerdan(litros):
    for comb in (0.0, 0.4, 1.2, 8.0):
        r = radio.responder("fuel", _foto(litros=litros, vueltas_comb=comb, consumo=1.0))
        _bien_dicho(r.detalle, "resumen")
    assert radio.responder("fuel", _foto(litros=1.0, vueltas_comb=0.0)).detalle.startswith(
        "Tienes un litro.")


def test_respuestas_con_todas_las_combinaciones():
    nombres = ("Verstappen", "El de delante")
    rivales = [None] + [radio.Rival(n, g, -0.5, True) for n in nombres for g in (0.05, 4.9, 45.0)]
    for kind, riv, comb, rest, temps, danos, pos in itertools.product(
            KINDS, rivales, (0.0, 0.4, 1.2, 3.0, 30.0), (None, 0.4, 2, 45),
            ((0, 0, 0, 0), (85, 85, 112, 85), (99, 85, 99, 85)),
            ((0, 0, 0, 0, 0), (0, 0, 40, 0, 0), (0, 0, 0, 70, 0), (0, 0, 0, 0, 35),
             (10, 0, 0, 0, 0)),
            (1, 24, 34)):
        detras = riv and radio.Rival(riv.nombre.replace("delante", "atrás"), riv.gap, -0.5, False)
        f = _foto(posicion=pos, coches=40, delante=riv, detras=detras, vueltas_comb=comb,
                  restantes=rest, temps=temps, danos=danos, litros=comb * 2.7)
        r = radio.responder(kind, f)
        _bien_dicho(r.texto, "respuesta")
        _bien_dicho(r.detalle, "resumen")


def test_bandera_azul_sin_nombre(eng, spoken, monkeypatch):
    monkeypatch.setattr(eng, "_in_corner", lambda: False)
    monkeypatch.setattr(eng._corner_map, "clear_ahead_m", lambda *a: float("inf"))
    eng._alert_times.clear()
    eng._reset_spotter()
    t = eng.Telemetry(speed=180, spline=0.30, track_len=7000, lap=3, session=2,
                      cars_data=[{"idx": 1, "spline": 0.29, "speed": 180, "lap": 4,
                                  "driver_name": ""}])
    eng._current = t
    eng._run_spotter(t)
    azules = [x for _, x in spoken if x.startswith("Bandera azul")]
    assert azules == ["Bandera azul — cede al líder, viene por detrás."]


# ─── 7. El daño que empeora de leve a moderado se dice ───────────────────────

def test_dano_de_leve_a_moderado_se_dice():
    m = radio.Memoria()
    assert radio.aviso_dano(m, "delante", "leve", choque=True, ahora=0)
    a = radio.aviso_dano(m, "delante", "seguir", choque=False, ahora=60)
    assert a and ("Puedes seguir" in a.texto or "con cuidado" in a.texto)
    b = radio.aviso_dano(m, "delante", "box", choque=False, ahora=70)
    assert b and b.importancia == radio.CRITICO


def test_coche_reparado_solo_se_anuncia_tras_haber_mandado_a_boxes():
    m = radio.Memoria()
    radio.aviso_dano(m, "delante", "seguir", choque=True, ahora=0)
    assert radio.dano_reparado(m) is None
    radio.aviso_dano(m, "delante", "box", choque=False, ahora=10)
    assert radio.dano_reparado(m)


def test_tras_reparar_un_dano_menor_el_siguiente_se_vuelve_a_decir():
    m = radio.Memoria()
    radio.aviso_dano(m, "delante", "seguir", choque=True, ahora=0)
    radio.dano_reparado(m)
    assert radio.aviso_dano(m, "detrás", "seguir", choque=False, ahora=30)


# ─── 2. Final de carrera por tiempo: se sabe lo que falta ────────────────────

@pytest.mark.parametrize("time_left, avance, faltan", [
    (60_000, 0.5, 0.5),
    (30_000, 0.9, 1.1),          # la bandera cae en la vuelta siguiente
    (0, 0.25, 0.75),
    (-700, 0.25, 0.75),
    (-90_000, 0.0, 1),
])
def test_vueltas_restantes_al_final_de_una_carrera_por_tiempo(time_left, avance, faltan):
    assert radio.vueltas_restantes(2, time_left, 150_000, avance) == pytest.approx(faltan)


def test_vueltas_restantes_distingue_por_vueltas_de_reloj_agotado():
    assert radio.vueltas_restantes(2, -1, 150_000) is None
    assert radio.vueltas_restantes(2, -1, 150_000, por_tiempo=True) == 1
    assert radio.vueltas_restantes(2, 0, 150_000, por_tiempo=False) is None


def _lento(**kw):
    base = dict(t="slow", session=2, time_left=600_000, track="spa", track_layout="", car="gt3")
    base.update(kw)
    return base


@pytest.fixture
def carrera(eng, spoken, monkeypatch):
    """Carrera en recta, sin red ni disco."""
    eng._alert_times.clear()
    eng._deferred_msgs.clear()
    monkeypatch.setattr(eng, "_connected", True)
    monkeypatch.setattr(eng, "_muted", False)
    monkeypatch.setattr(eng, "_gap_mode", False)
    monkeypatch.setattr(eng, "_prev_position", -1)
    monkeypatch.setattr(eng, "_prev_best_lap_ms", 0.0)
    monkeypatch.setattr(eng, "_prev_dmg_max", 0.0)
    monkeypatch.setattr(eng, "_race_finished", False)
    monkeypatch.setattr(eng, "_reloj_visto", False, raising=False)
    monkeypatch.setattr(eng, "_last_session", -1)
    monkeypatch.setattr(eng, "_vuelta_viva", -1, raising=False)
    monkeypatch.setattr(eng, "_in_corner", lambda: False)
    monkeypatch.setattr(eng._corner_map, "clear_ahead_m", lambda *a: float("inf"))
    monkeypatch.setattr(eng, "_parse_tyre_range", lambda car: (75.0, 95.0))
    monkeypatch.setattr(eng.victor_memory, "record_session_patterns", lambda *a, **k: None)
    monkeypatch.setattr(eng.victor_memory, "record_debrief", lambda *a, **k: None)
    t = eng.Telemetry(speed=180, spline=0.5, track_len=7000, position=4, cars=11, lap=8,
                      session=2, track="spa", car="gt3", fuel=2.0, fuel_laps=1.2,
                      best_lap_ms=150_000, last_lap_ms=151_000)
    t.tyre_fl = t.tyre_fr = t.tyre_rl = t.tyre_rr = 85.0
    monkeypatch.setattr(eng, "_current", t)

    class P:
        pass
    p = P()
    p.eng, p.t, p.spoken = eng, t, spoken
    p.dicho = lambda: [x for _, x in spoken]
    yield p
    eng._deferred_msgs.clear()


@pytest.mark.parametrize("time_left", [40_000, 0, -1, -2_500])
def test_sin_falso_box_box_en_la_ultima_vuelta_por_tiempo(carrera, time_left):
    carrera.eng._ingerir_lento(_lento(time_left=600_000))      # el reloj corrió
    carrera.eng._ingerir_lento(_lento(time_left=time_left))
    carrera.eng._check_proactive_alerts()
    assert not set(carrera.dicho()) & set(radio.FRASES["combustible_critico"]), carrera.dicho()


def test_tras_la_bandera_no_se_habla_de_combustible(carrera, monkeypatch):
    monkeypatch.setattr(carrera.eng, "_race_finished", True)
    carrera.t.fuel_laps = 0.4
    carrera.eng._check_proactive_alerts()
    assert carrera.dicho() == []


# ─── 6. «Sin conexión» solo si el LLM no contestó ────────────────────────────

_SIN_CONEXION = "Sin conexión con el cerebro ahora."
_LARGA = "Yo " + "creo que " * 20 + "deberías parar."
_SETUP_20 = ("Baja un punto el alerón trasero y sube algo la presión delantera para que el coche "
             "gire mejor en curvas lentas.")


@pytest.fixture
def pregunta(carrera, tmp_path, monkeypatch):
    def run(texto, respuesta_llm):
        wav = tmp_path / "rec.wav"
        wav.write_bytes(b"")
        monkeypatch.setattr(carrera.eng, "_transcribe", lambda p: f"Victor, {texto}")
        monkeypatch.setattr(carrera.eng, "_groq", lambda p, **k: respuesta_llm)
        monkeypatch.setattr(carrera.eng, "_get_setup_context", lambda *a: ("setup",))
        carrera.spoken.clear()
        carrera.eng._handle_voice(str(wav))
        return carrera.dicho()
    carrera.di = run
    return carrera


@pytest.mark.parametrize("texto", ["cuéntame algo", "¿qué alerón llevo?"])
def test_sin_conexion_solo_con_respuesta_vacia(pregunta, texto):
    assert pregunta.di(texto, "") == [_SIN_CONEXION]
    assert pregunta.di(texto, "  ") == [_SIN_CONEXION]
    larga = pregunta.di(texto, _LARGA)
    assert larga != [_SIN_CONEXION] and "respuesta corta" in larga[0]


def test_cifra_inventada_tampoco_es_falta_de_conexion(pregunta):
    out = pregunta.di("cuéntame algo", "Entra en la vuelta 27.")
    assert "27" not in out[0] and out != [_SIN_CONEXION] and "respuesta corta" in out[0]


def test_setup_admite_hasta_veinticinco_palabras(pregunta):
    assert 14 < radio.palabras(_SETUP_20) <= 25
    assert pregunta.di("¿qué alerón llevo?", _SETUP_20) == [_SETUP_20]
    assert pregunta.di("cuéntame algo", _SETUP_20) != [_SETUP_20]      # lo demás, catorce


# ─── 1. Lo que no llega a sonar no queda anotado como dicho ──────────────────

def test_memoria_olvidar_devuelve_lo_que_habia():
    m = radio.Memoria()
    leve = m.decir("fuel", 1, ahora=0, rearme=600)
    grave = m.decir("fuel", 2, ahora=10, rearme=600)
    m.olvidar(grave)                                  # el grave no sonó
    assert not m.decir("fuel", 1, ahora=20, rearme=600)    # el leve sí se oyó
    assert m.decir("fuel", 2, ahora=30, rearme=600)
    m.reset()
    m.olvidar(leve)                                   # de otra carrera: nada


def test_memoria_olvidar_en_cualquier_orden():
    m = radio.Memoria()
    leve = m.decir("fuel", 1, ahora=0, rearme=600)
    grave = m.decir("fuel", 2, ahora=10, rearme=600)
    m.olvidar(leve)
    assert not m.decir("fuel", 2, ahora=20, rearme=600)    # el grave sigue en espera
    m.olvidar(grave)
    assert m.decir("fuel", 1, ahora=30, rearme=600)


class _Pista:
    """Recta o curva a voluntad, y la cola de TTS atendida a mano."""

    def __init__(self, p, monkeypatch):
        self.p, self.eng, self.t = p, p.eng, p.t
        self.curva, self.sonado = False, []
        monkeypatch.setattr(p.eng, "_in_corner", lambda: self.curva)
        monkeypatch.setattr(p.eng, "_speak_piper", lambda s: self.sonado.append(s) or True)
        monkeypatch.setattr(p.eng, "_ducker",
                            type("D", (), {"duck": lambda s: None, "restore": lambda s: None})())

    def atender(self):
        """Lo que hace el hilo de TTS con lo encolado."""
        while self.p.spoken:
            self.eng._atender(*self.p.spoken.pop(0))

    def vencer(self):
        self.eng._drenar_diferidos(self.eng.time.time() + 10_000)


@pytest.fixture
def recta(carrera, monkeypatch):
    carrera.t.fuel_laps = 3.2                    # «combustible para tres vueltas»
    carrera.t.time_left = 3_000_000
    return _Pista(carrera, monkeypatch)


def test_aviso_vencido_en_curva_se_vuelve_a_decir(recta, capsys):
    recta.curva = True
    recta.eng._check_proactive_alerts()
    assert len(recta.eng._deferred_msgs) == 1
    recta.vencer()
    assert "descartado" in capsys.readouterr().out
    recta.curva = False
    recta.eng._check_proactive_alerts()
    recta.atender()
    assert len(recta.sonado) >= 1 and "combustible" in " ".join(recta.sonado).lower()


def test_mientras_espera_no_se_encola_otro_igual(recta):
    recta.curva = True
    for _ in range(5):
        recta.eng._check_proactive_alerts()
    assert len(recta.eng._deferred_msgs) == 1


def test_aviso_callado_se_vuelve_a_decir_al_volver(recta, monkeypatch, capsys):
    monkeypatch.setattr(recta.eng, "_muted", True)
    recta.eng._check_proactive_alerts()
    recta.atender()
    assert recta.sonado == [] and "descartado" in capsys.readouterr().out.lower()
    monkeypatch.setattr(recta.eng, "_muted", False)
    recta.eng._check_proactive_alerts()
    recta.atender()
    assert "combustible" in " ".join(recta.sonado).lower()


def test_callado_no_llena_el_log(recta, monkeypatch, capsys):
    monkeypatch.setattr(recta.eng, "_muted", True)
    for _ in range(30):
        recta.eng._check_proactive_alerts()
        recta.atender()
    assert capsys.readouterr().out.lower().count("descartado") <= 3     # una por variante


def test_lo_que_si_sono_no_se_repite(recta):
    for _ in range(5):
        recta.eng._check_proactive_alerts()
        recta.atender()
    assert len([x for x in recta.sonado if "ombustible" in x]) <= 2
    dicho = list(recta.sonado)
    recta.eng._check_proactive_alerts()
    recta.atender()
    assert recta.sonado == dicho


def test_gomas_bien_perdido_se_vuelve_a_decir(recta):
    recta.t.fuel_laps = 12.0
    recta.t.tyre_rl = recta.t.tyre_rr = 110.0
    recta.eng._check_proactive_alerts()
    recta.atender()
    recta.t.tyre_rl = recta.t.tyre_rr = 85.0
    recta.curva = True
    recta.eng._check_proactive_alerts()          # «bien otra vez» espera y vence
    recta.vencer()
    recta.curva, recta.sonado[:] = False, []
    recta.eng._check_proactive_alerts()
    recta.atender()
    assert any("bien" in x.lower() for x in recta.sonado), recta.sonado


def test_puesto_perdido_que_no_sono_lo_dice_la_vuelta(recta, monkeypatch):
    recta.t.fuel_laps = 12.0
    monkeypatch.setattr(recta.eng, "_prev_position", 2)
    monkeypatch.setattr(recta.eng, "_pos_dicha", 2)
    recta.curva = True
    recta.eng._check_proactive_alerts()          # «ahora cuarto» espera y vence
    recta.vencer()
    recta.curva = False
    recta.eng._announce_lap(2, 151_000, 2.7, 4)
    recta.atender()
    assert any("cuarto" in x.lower() for x in recta.sonado), recta.sonado


def test_vuelta_vencida_no_bloquea_el_rival(recta):
    recta.t.fuel_laps = 12.0
    recta.t.cars_data = [{"idx": 5, "race_pos": 5, "spline": 0.494, "speed": 180,
                          "driver_name": "Perez"}]
    recta.eng._gap_snapshots[5].extend([3.0, 0.9])        # se acerca
    recta.curva = True
    recta.eng._announce_lap(2, 151_000, 2.7, 4)
    assert any("Perez" in m[1] for m in recta.eng._deferred_msgs)
    recta.vencer()
    recta.curva = False
    recta.eng._announce_lap(3, 151_000, 2.7, 4)
    recta.atender()
    assert any("Perez" in x for x in recta.sonado), recta.sonado


# ─── 5. «Cállate» no deja las preguntas sin respuesta ────────────────────────

@pytest.mark.parametrize("texto", [
    "¿cuánto combustible me queda?", "dame detalles", "cuéntame algo", "modo gap", "para los gaps"])
def test_callado_las_preguntas_se_contestan(recta, pregunta, monkeypatch, texto):
    monkeypatch.setattr(recta.eng, "_muted", True)
    monkeypatch.setattr(recta.eng, "_ultimo_detalle", "Quedan veinte litros.")
    pregunta.di(texto, "")
    recta.atender()
    assert len(recta.sonado) >= 1, "la respuesta se descartó"


def test_callado_sigue_callando_los_avisos(recta, monkeypatch):
    monkeypatch.setattr(recta.eng, "_muted", True)
    recta.eng._say("Gomas bien otra vez.")
    recta.atender()
    assert recta.sonado == []


def test_respuesta_en_curva_no_vence(recta, pregunta, monkeypatch):
    recta.curva = True
    pregunta.di("¿cuánto combustible me queda?", "")
    recta.vencer()                                     # pasa mucho rato
    assert len(recta.eng._deferred_msgs) == 1
    recta.curva = False
    recta.vencer()
    recta.atender()
    assert recta.sonado


def test_respuesta_larga_acaba_sonando_aunque_no_haya_recta_suficiente(recta, monkeypatch):
    reloj = [1_000_000.0]
    monkeypatch.setattr(recta.eng.time, "time", lambda: reloj[0])
    monkeypatch.setattr(recta.eng._corner_map, "clear_ahead_m", lambda *a: 10.0)
    monkeypatch.setattr(recta.eng, "_muted", True)
    recta.eng._say("Sí, alcanza. Te sobran dos vueltas.", pedida=True)
    assert recta.eng._deferred_msgs
    reloj[0] += 30
    for _ in range(4):
        recta.eng._drenar_diferidos(reloj[0])
        recta.atender()
        reloj[0] += 30
    assert " ".join(recta.sonado) == "Sí, alcanza. Te sobran dos vueltas."


# ─── 3. La vuelta que se anuncia es la que se acaba de cerrar ────────────────

def _correr_vueltas(p, tiempos, sesion=2, desde=0, mejor=0, nivel="entrenador"):
    """El bucle principal mirando la telemetría vuelta a vuelta, como en pista.
    Devuelve (vuelta, texto dicho) de cada cruce de meta."""
    eng = p.eng
    visto, salida = eng._Visto(), []

    def mirar(**kw):
        nonlocal visto
        for k, v in kw.items():
            setattr(p.t, k, v)
        visto, cerrada, _fin = eng._paso_carrera(visto, eng.replace(p.t))
        return cerrada

    p.t.session = sesion
    assert mirar(lap=desde, last_lap_ms=0, best_lap_ms=mejor) is None
    for n, ms in enumerate(tiempos, start=desde + 1):
        mejor = min(mejor, ms) if mejor else ms          # AC lo actualiza al cruzar
        cerrada = mirar(lap=n, last_lap_ms=ms, best_lap_ms=mejor)
        assert cerrada and cerrada[:2] == (n, ms), cerrada
        p.spoken.clear()
        eng._announce_lap(n, ms, 2.7, 4, cerrada[2])
        salida.append((n, " ".join(p.dicho())))
        assert mirar() is None                           # una vez por vuelta
    return salida


def test_la_primera_vuelta_se_anuncia_y_no_hay_records_falsos(carrera):
    dicho = _correr_vueltas(carrera, [140_000, 145_000, 143_000], sesion=1)
    assert dicho[0] == (1, "Veinte cero.")
    assert [n for n, _ in dicho] == [1, 2, 3]
    assert not any(palabra in texto for _, texto in dicho
                   for palabra in ("Mejor vuelta", "Récord", "rápida")), dicho
    assert dicho[2][1] == "Veintitrés cero. A tres segundos."


def test_record_solo_contra_la_mejor_de_verdad_aunque_victor_llegue_tarde(carrera):
    # Victor arranca en la vuelta 5 de una clasificación: AC ya tenía 2:20.
    dicho = _correr_vueltas(carrera, [145_000, 143_000, 139_000], sesion=1, desde=4,
                            mejor=140_000)
    assert dicho[0][1] == "Veinticinco cero. A cinco segundos."
    assert dicho[1][1] == "Veintitrés cero. A tres segundos."
    assert "Diecinueve cero" in dicho[2][1] and "A " not in dicho[2][1]


def test_conectar_a_media_carrera_no_anuncia_una_vuelta_vieja(eng):
    visto, cerrada, _ = eng._paso_carrera(eng._Visto(), eng.Telemetry(lap=0))
    visto, cerrada, _ = eng._paso_carrera(visto, eng.Telemetry(lap=6, last_lap_ms=150_000))
    assert cerrada is None


def test_el_mejor_de_ac_cuando_no_hay_ninguno_no_cuenta(eng):
    assert eng._mejor_valida(0.0, 2_147_483_647.0) == 0.0
    assert eng._mejor_valida(0.0, 150_000.0, 149_000.0) == 149_000.0


def test_el_historial_guarda_la_primera_vuelta_con_su_numero(eng):
    eng._lap_history.clear()
    t = eng.Telemetry(lap=1, last_lap_ms=140_000, position=3)
    assert eng._registrar_vuelta(0, t, 2.7)
    t2 = eng.Telemetry(lap=2, last_lap_ms=145_000, position=3)
    assert eng._registrar_vuelta(1, t2, 2.7)
    assert [(r.lap, r.time_ms) for r in eng._lap_history] == [(1, 140_000), (2, 145_000)]
    assert not eng._registrar_vuelta(2, t2, 2.7)          # misma vuelta
    assert not eng._registrar_vuelta(0, eng.Telemetry(lap=7, last_lap_ms=1e5), 2.7)


# ─── 4. El debrief suena al cruzar meta con el reloj agotado ─────────────────

def _finales(eng, miradas, sesion=2):
    """Índices de las miradas (vuelta, time_left[, sesión]) en que hay bandera."""
    visto, out = eng._Visto(), []
    for i, (vuelta, reloj, *resto) in enumerate(miradas):
        t = eng.Telemetry(lap=vuelta, time_left=reloj, session=resto[0] if resto else sesion,
                          last_lap_ms=150_000)
        visto, _cerrada, fin = eng._paso_carrera(visto, t)
        if fin:
            out.append(i)
    return out


@pytest.mark.parametrize("agotado", [0, -1, -1_830])
def test_bandera_en_el_primer_cruce_tras_agotarse_el_reloj(eng, agotado):
    miradas = [(6, 90_000), (7, 40_000), (7, 800), (7, agotado), (7, agotado - 5),
               (8, -30_000), (8, -31_000), (9, -180_000)]
    assert _finales(eng, miradas) == [5]                  # una sola vez


def test_sin_bandera_por_vueltas_ni_fuera_de_carrera(eng):
    assert _finales(eng, [(1, -1), (2, -1), (3, -1)]) == []
    assert _finales(eng, [(1, 500), (1, 0), (2, 0)], sesion=1) == []
    # Clasificación por tiempo y después carrera por vueltas: no arrastra el reloj.
    assert _finales(eng, [(3, 500, 1), (0, -1, 2), (1, -1, 2), (2, -1, 2)]) == []


def test_bucle_principal_lanza_el_debrief(correr_main):
    llamadas = correr_main([
        dict(lap=0, time_left=400_000), dict(lap=1, time_left=250_000),
        dict(lap=2, time_left=100_000), dict(lap=2, time_left=-1_200),
        dict(lap=3, time_left=-40_000), dict(lap=3, time_left=-41_000),
    ])
    assert [v for v, *_ in llamadas["vueltas"]] == [1, 2, 3]
    assert llamadas["debriefs"] == 1


@pytest.fixture
def correr_main(carrera, monkeypatch):
    """Ejecuta `main()` de verdad sin hilos de fondo, audio ni modelos: cada
    vuelta del bucle ve la siguiente telemetría del guion."""
    eng = carrera.eng

    def run(guion):
        llamadas = {"vueltas": [], "debriefs": 0}
        pasos = iter(guion)

        class Hilo:
            def __init__(self, target=None, args=(), **kw):
                self.target, self.args = target, args

            def start(self):
                if self.target is eng._announce_lap:
                    llamadas["vueltas"].append(self.args)
                elif self.target is eng._post_race_debrief:
                    llamadas["debriefs"] += 1

        def dormir(_s):
            paso = next(pasos, None)
            if paso is None:
                raise KeyboardInterrupt
            for k, v in paso.items():
                if callable(v):
                    v()
                else:
                    setattr(eng._current, k, v)

        eng._current = carrera.t
        carrera.t.status, carrera.t.speed, carrera.t.lap = 2, 180, 0
        carrera.t.last_lap_ms, carrera.t.best_lap_ms = 150_000, 150_000
        monkeypatch.setattr(eng.threading, "Thread", Hilo)
        monkeypatch.setattr(eng.time, "sleep", dormir)
        monkeypatch.setattr(eng, "_race_started", True)
        monkeypatch.setattr(eng, "_pre_race_done", True)
        monkeypatch.setattr(eng, "_car_db", eng._car_db)     # main() lo reasigna
        monkeypatch.setattr(eng, "_build_car_db", lambda: {})
        monkeypatch.setattr(eng, "_load_piper", lambda: None)
        monkeypatch.setattr(eng, "_say", lambda *a, **k: None)
        monkeypatch.setattr(eng, "_check_proactive_alerts", lambda: None)
        monkeypatch.setattr(eng.cfg, "LOCAL_LLM_MODEL", "")
        monkeypatch.setattr(eng.victor_brain, "preload_local_stt", lambda: None)
        monkeypatch.setattr(eng._ducker, "restore", lambda: None)
        monkeypatch.setattr(eng._tts_pq, "put", lambda item: None)
        import atexit
        import signal
        monkeypatch.setattr(atexit, "register", lambda *a, **k: None)
        monkeypatch.setattr(signal, "signal", lambda *a: None)
        eng.main()
        return llamadas
    return run


# ─── 10. Nada pasa de una carrera a la siguiente ─────────────────────────────

def _vivir(eng, t, **cambios):
    """Un paquete rápido ya publicado: lo que mira la detección de reinicio."""
    for k, v in cambios.items():
        setattr(t, k, v)
    eng._vigilar_reinicio(t)


def _ensuciar(eng):
    eng._memoria.decir("fuel", 2, eng.time.time(), 600)
    eng._pos_dicha, eng._prev_best_lap_ms = 3, 140_000.0
    eng._lap_history.append(eng.LapRecord(lap=7, time_ms=140_000, fuel_used=2.7, pos=3))
    eng._gap_snapshots[5].append(1.0)
    eng._race_finished = True
    eng._best_splits_v6 = [40_000, 50_000, 50_000]


def _limpio(eng):
    return (eng._memoria.decir("fuel", 1, eng.time.time(), 600) is not None
            and eng._pos_dicha == 0 and eng._prev_best_lap_ms == 0.0
            and not eng._lap_history and not eng._gap_snapshots and not eng._race_finished)


def test_reiniciar_la_carrera_borra_lo_de_la_anterior(carrera):
    eng, t = carrera.eng, carrera.t
    eng._reset_sector_state()
    _vivir(eng, t, lap=8)
    _ensuciar(eng)
    _vivir(eng, t, lap=0)                      # el contador retrocede: salida nueva
    assert _limpio(eng)
    assert eng._best_sector_splits()           # misma pista y coche: sectores válidos


def test_un_paquete_de_menu_no_es_un_reinicio(carrera):
    eng, t = carrera.eng, carrera.t
    _vivir(eng, t, lap=8, status=2)
    _ensuciar(eng)
    _vivir(eng, t, lap=0, status=3)            # pausa
    _vivir(eng, t, lap=8, status=2)
    assert not _limpio(eng)


@pytest.mark.parametrize("cambio", [dict(track="monza"), dict(car="otro"),
                                    dict(track_layout="gp")])
def test_otra_pista_o_coche_no_arrastra_records(carrera, cambio):
    eng = carrera.eng
    eng._ingerir_lento(_lento())
    _ensuciar(eng)
    eng._ingerir_lento(_lento(**cambio))       # misma sesión
    assert _limpio(eng) and eng._best_sector_splits() == []


def test_cambiar_de_sesion_en_la_misma_pista_conserva_los_sectores(carrera):
    eng = carrera.eng
    eng._ingerir_lento(_lento(session=1))
    _ensuciar(eng)
    eng._ingerir_lento(_lento(session=2))
    assert _limpio(eng) and eng._best_sector_splits()


@pytest.mark.parametrize("cambio", [dict(lap=0), dict(lap=8, track="monza"),
                                    dict(lap=8, car="otro"), dict(lap=8, session=1)])
def test_el_bucle_olvida_la_vuelta_y_el_reloj_al_empezar_otra_tanda(eng, cambio):
    base = dict(session=2, track="spa", car="gt3", last_lap_ms=150_000, best_lap_ms=140_000)
    visto, _, _ = eng._paso_carrera(eng._Visto(), eng.Telemetry(lap=7, time_left=900, **base))
    visto, _, _ = eng._paso_carrera(visto, eng.Telemetry(lap=7, time_left=0, **base))
    assert visto.agotado
    nuevo, cerrada, fin = eng._paso_carrera(
        visto, eng.Telemetry(time_left=600_000, **{**base, **cambio}))
    assert cerrada is None and not fin and not nuevo.agotado and nuevo.vuelta == cambio["lap"]


def test_bucle_principal_tras_reiniciar_vuelve_a_la_vuelta_uno_y_al_debrief(correr_main, eng):
    def lector(**cambios):
        """Un paso en el que además publica el hilo de telemetría."""
        def publicar():
            eng._vigilar_reinicio(eng._current)
            if eng._current.lap >= 1:
                eng._race_started = True
        return {**cambios, "publicar": publicar}

    carrera_entera = [lector(lap=0, time_left=200_000), lector(lap=1, time_left=900),
                      lector(lap=1, time_left=-500), lector(lap=2, time_left=-9_000)]
    salida_nueva = [lector(lap=0, time_left=200_000, best_lap_ms=0.0),
                    lector(lap=1, time_left=900, best_lap_ms=150_000),
                    lector(lap=1, time_left=-500), lector(lap=2, time_left=-9_000)]
    llamadas = correr_main(carrera_entera + salida_nueva)
    assert [v for v, *_ in llamadas["vueltas"]] == [1, 2, 1, 2]
    assert llamadas["vueltas"][2][4] == 0.0            # sin la mejor de la anterior
    assert llamadas["vueltas"][2][5] == 150_000        # y la de AC tras el cruce
    assert llamadas["debriefs"] == 2


def test_el_hilo_de_telemetria_detecta_la_salida_repetida(carrera, monkeypatch, tmp_path):
    """`_file_worker` de verdad leyendo paquetes rápidos de un archivo."""
    eng = carrera.eng
    ruta = tmp_path / "fast.json"
    vueltas = iter([3, 4, 0])
    reloj = [1_000_000.0]
    paso = [0]

    class Fin(BaseException):
        pass

    def publicar():
        n = next(vueltas, None)
        if n is None:
            raise Fin
        paso[0] += 1
        ruta.write_text(json.dumps(dict(t="fast", status=2, lap=n, speed=180)))
        eng.os.utime(ruta, (paso[0], paso[0]))

    def dormir(_s):
        reloj[0] += 1.0
        if paso[0] == 2:
            _ensuciar(eng)          # lo acumulado antes de repetir la salida
        publicar()

    monkeypatch.setattr(eng, "TELEM_FAST_SHM", str(ruta))
    monkeypatch.setattr(eng, "TELEM_SLOW_SHM", str(tmp_path / "slow.json"))
    monkeypatch.setattr(eng.time, "time", lambda: reloj[0])
    monkeypatch.setattr(eng.time, "sleep", dormir)
    monkeypatch.setattr(eng._corner_map, "reset", lambda *a: None)
    monkeypatch.setattr(eng, "_current", carrera.t)
    publicar()
    with pytest.raises(Fin):
        eng._file_worker()
    assert eng._current.lap == 0 and _limpio(eng)


# ─── Revisión: el reloj a cero no es la meta si no va líder ──────────────────

def _final(carrera, *, lider_vueltas=None, lider_spline=0.0, **mio):
    """Un paquete en pista, como lo ve el hilo de telemetría."""
    eng, t = carrera.eng, carrera.t
    for k, v in mio.items():
        setattr(t, k, v)
    t.cars_data = [] if lider_vueltas is None else [
        {"idx": 1, "race_pos": 1, "lap": lider_vueltas, "spline": lider_spline}]
    eng._vigilar_final(t, eng.time.time())
    return eng._faltan_vueltas(t)


def test_si_cruza_antes_que_el_lider_le_queda_otra_vuelta(carrera):
    carrera.eng._reloj_visto = True
    # P5, reloj agotado; el líder va por detrás en la pista: yo cruzo primero.
    faltan = _final(carrera, position=5, time_left=-2000, spline=0.6,
                    lider_vueltas=8, lider_spline=0.2)
    assert faltan == pytest.approx(1.4)


def test_si_el_lider_va_delante_en_la_pista_solo_queda_esta(carrera):
    carrera.eng._reloj_visto = True
    faltan = _final(carrera, position=5, time_left=-2000, spline=0.6,
                    lider_vueltas=8, lider_spline=0.9)
    assert faltan == pytest.approx(0.4)


def test_con_el_lider_ya_en_meta_solo_queda_esta(carrera):
    carrera.eng._reloj_visto = True
    _final(carrera, position=5, time_left=-2000, spline=0.5, lider_vueltas=8, lider_spline=0.9)
    faltan = _final(carrera, position=5, time_left=-9000, spline=0.6,
                    lider_vueltas=9, lider_spline=0.05)
    assert faltan == pytest.approx(0.4)


def test_antes_de_agotarse_tambien_manda_el_lider(carrera):
    carrera.eng._reloj_visto = True
    # Quedan 5 s: el líder no llega a meta antes, así que su bandera cae tras mi cruce.
    faltan = _final(carrera, position=5, time_left=5000, spline=0.6,
                    lider_vueltas=8, lider_spline=0.2)
    assert faltan == pytest.approx(1.4)


def test_sin_datos_del_lider_se_cuenta_hasta_su_propio_cruce(carrera):
    carrera.eng._reloj_visto = True
    assert _final(carrera, position=5, time_left=-2000, spline=0.6) == pytest.approx(0.4)
    assert _final(carrera, position=1, time_left=-2000, spline=0.6) == pytest.approx(0.4)


def test_el_resumen_adelantado_no_calla_el_combustible(carrera):
    eng = carrera.eng
    eng._reloj_visto = True
    eng._race_finished = True          # sonó al cruzar, pero el líder no ha llegado
    _final(carrera, position=5, time_left=-2000, spline=0.99, lider_vueltas=8, lider_spline=0.3)
    _final(carrera, position=5, time_left=-9000, spline=0.02, lap=9,
           lider_vueltas=8, lider_spline=0.4)
    carrera.t.fuel, carrera.t.fuel_laps = 2.0, 0.7
    eng._check_proactive_alerts()
    assert any(x in eng.radio.FRASES["combustible_critico"] for x in carrera.dicho())


def test_tras_la_bandera_de_verdad_no_se_pide_combustible(carrera):
    eng = carrera.eng
    eng._reloj_visto = True
    eng._race_finished = True
    _final(carrera, position=5, time_left=-2000, spline=0.9, lider_vueltas=8, lider_spline=0.95)
    _final(carrera, position=5, time_left=-9000, spline=0.02, lap=9,
           lider_vueltas=9, lider_spline=0.1)
    carrera.t.fuel, carrera.t.fuel_laps = 2.0, 0.3
    eng._check_proactive_alerts()
    assert carrera.dicho() == []


# ─── Revisión: una vuelta que AC no cuenta no es récord ni referencia ────────

def test_una_vuelta_anulada_no_es_record_ni_tapa_el_siguiente(carrera):
    eng, t = carrera.eng, carrera.t
    t.session = 3

    def cerrar(n, ms, previo_ac, ahora_ac):
        t.lap, t.last_lap_ms, t.best_lap_ms = n, ms, ahora_ac
        del carrera.spoken[:]
        eng._announce_lap(n, ms, 2.7, 1, previo_ac, ahora_ac)
        return " ".join(carrera.dicho())

    cerrar(2, 100_000, 0.0, 100_000)
    anulada = cerrar(3, 90_000, 100_000, 100_000)       # AC sigue con la de 100
    buena = cerrar(4, 95_000, 100_000, 95_000)
    records = [r.format(t="").split(".")[0].strip(" ,:") for r in eng.radio._RECORD]
    es_record = lambda frase: any(r and r.lower() in frase.lower() for r in records)
    assert not es_record(anulada) and es_record(buena)


# ─── Revisión: «sin vuelta todavía» como número enorme ───────────────────────

def test_el_numero_enorme_no_es_una_vuelta_de_referencia(carrera):
    eng, t = carrera.eng, carrera.t
    t.best_lap_ms, t.last_lap_ms = 2_147_483_647, 100_000
    t.time_left, t.spline = 600_000, 0.5
    assert eng._ref_lap_ms(t) == 100_000
    assert eng._faltan_vueltas(t) > 6


# ─── Revisión: cruzar justo cuando el reloj llega a cero ─────────────────────

def test_cruzar_antes_de_que_llegue_el_paquete_del_reloj_tambien_cuenta(eng):
    base = dict(session=2, track="spa", car="gt3", last_lap_ms=150_000)
    antes = eng.Telemetry(lap=7, time_left=700, reloj_leido=1000.0, **base)
    visto, _, _ = eng._paso_carrera(eng._Visto(), antes, 1000.1)
    visto, _, _ = eng._paso_carrera(visto, antes, 1000.9)          # ya son -200 ms
    despues = eng.Telemetry(lap=8, time_left=700, reloj_leido=1000.0, **base)
    _, _, fin = eng._paso_carrera(visto, despues, 1001.0)
    assert fin


def test_el_paquete_lento_anota_cuando_se_escribio_el_reloj(carrera):
    eng = carrera.eng
    eng._ingerir_lento(_lento(time_left=700), 1234.5)
    assert eng._current.reloj_leido == 1234.5


def test_el_hilo_de_telemetria_sigue_al_lider_al_agotarse_el_reloj(carrera, monkeypatch, tmp_path):
    eng = carrera.eng
    ruta = tmp_path / "fast.json"
    reloj = [1_000_000.0]
    paso = [0]

    class Fin(BaseException):
        pass

    def publicar():
        if paso[0]:
            raise Fin
        paso[0] = 1
        lider = {"idx": 1, "race_pos": 1, "lap": 12, "spline": 0.3}
        ruta.write_text(json.dumps(dict(t="fast", status=2, lap=11, position=5, speed=180,
                                        cars_data=[lider])))

    def dormir(_s):
        reloj[0] += 1.0
        publicar()

    carrera.t.time_left = -2000
    monkeypatch.setattr(eng, "_reloj_visto", True)
    monkeypatch.setattr(eng, "_final", eng._Final())
    monkeypatch.setattr(eng, "TELEM_FAST_SHM", str(ruta))
    monkeypatch.setattr(eng, "TELEM_SLOW_SHM", str(tmp_path / "slow.json"))
    monkeypatch.setattr(eng.time, "time", lambda: reloj[0])
    monkeypatch.setattr(eng.time, "sleep", dormir)
    monkeypatch.setattr(eng._corner_map, "reset", lambda *a: None)
    monkeypatch.setattr(eng, "_current", carrera.t)
    publicar()
    with pytest.raises(Fin):
        eng._file_worker()
    assert eng._final.lider_al_cero == 12


def _gastar(eng, consumo, vuelta, desde, litros, pasos=200, inicio_ms=0.0):
    """Una vuelta paquete a paquete; devuelve el tanque y lo que dijo cada paquete."""
    dichos = []
    for i in range(pasos):
        dichos.append(consumo.actualizar(eng.Telemetry(
            lap=vuelta, fuel=round(desde - litros * i / pasos, 2),
            lap_time_ms=inicio_ms + i * 500)))
    return round(desde - litros, 2), dichos


def test_el_consumo_es_el_de_la_vuelta_entera_y_no_el_de_un_paquete(eng):
    c = eng._Consumo()
    tanque, d0 = _gastar(eng, c, 0, 60.0, 2.8)
    tanque, d1 = _gastar(eng, c, 1, tanque, 2.6)
    _, d2 = _gastar(eng, c, 2, tanque, 2.6)
    assert not any(d0)
    assert d1[0] == pytest.approx(2.8, abs=0.03) and not any(d1[1:])
    assert d2[0] == pytest.approx(2.6, abs=0.03)


def test_repostar_a_mitad_de_vuelta_no_falsea_el_consumo(eng):
    c = eng._Consumo()
    tanque, _ = _gastar(eng, c, 0, 20.0, 1.4)
    tanque, _ = _gastar(eng, c, 0, tanque + 40, 1.4, inicio_ms=100_000)
    assert c.actualizar(eng.Telemetry(lap=1, fuel=tanque)) == pytest.approx(2.8, abs=0.03)


def test_vuelta_vista_a_medias_no_cuenta_para_el_consumo(eng):
    c = eng._Consumo()
    tanque, _ = _gastar(eng, c, 4, 30.0, 0.9, inicio_ms=90_000)
    tanque, d = _gastar(eng, c, 5, tanque, 2.7)
    assert d[0] == 0.0
    assert c.actualizar(eng.Telemetry(lap=6, fuel=tanque)) == pytest.approx(2.7, abs=0.03)


def test_volver_a_empezar_no_cuenta_como_consumo(eng):
    c = eng._Consumo()
    _gastar(eng, c, 3, 50.0, 2.0)
    assert c.actualizar(eng.Telemetry(lap=0, fuel=30.0)) == 0.0
    tanque, _ = _gastar(eng, c, 0, 30.0, 2.5)
    assert c.actualizar(eng.Telemetry(lap=1, fuel=tanque)) == pytest.approx(2.5, abs=0.03)
