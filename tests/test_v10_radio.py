"""Radio de Victor: decir solo lo que cambia una decisión, corto y una vez.

Pruebas del módulo puro `victor_radio` (presupuestos de palabras, números
hablados, nivel de charla, memoria de avisos, mensajes deterministas, recorte
de la respuesta del LLM y comandos de voz).
"""
from __future__ import annotations

import itertools

import pytest

import victor_radio as radio


# ─── Números hablados ────────────────────────────────────────────────────────

@pytest.mark.parametrize("n, dicho", [
    (0, "cero"), (1, "uno"), (16, "dieciséis"), (22, "veintidós"), (30, "treinta"),
    (42, "cuarenta y dos"), (99, "noventa y nueve"), (100, "cien"), (115, "ciento quince"),
])
def test_numero(n, dicho):
    assert radio.numero(n) == dicho


@pytest.mark.parametrize("ms, dicho", [
    (102600, "cuarenta y dos seis"),          # sin el minuto
    (153935, "treinta y tres nueve"),
    (59000, "cincuenta y nueve cero"),
    (125300, "cero cinco tres"),              # 2:05.3
    (119960, "dos minutos clavados"),       # redondea a 2:00.0: se dice el minuto
])
def test_tiempo(ms, dicho):
    assert radio.tiempo(ms) == dicho


@pytest.mark.parametrize("s, dicho", [
    (0.05, "una décima"), (0.1, "una décima"), (0.2, "dos décimas"), (0.84, "ocho décimas"),
    (0.97, "un segundo"), (1.4, "uno coma cuatro"), (2.0, "dos segundos"),
    (2.96, "tres segundos"), (12.4, "doce segundos"),
])
def test_diferencia(s, dicho):
    assert radio.diferencia(s) == dicho


@pytest.mark.parametrize("v, dicho", [
    (0.6, "menos de una vuelta"), (1.9, "una vuelta"), (2.9, "dos vueltas"), (12.0, "doce vueltas"),
])
def test_vueltas_hacia_abajo(v, dicho):
    assert radio.vueltas(v) == dicho


# ─── Palabras y recorte del LLM ──────────────────────────────────────────────

def test_palabras_no_cuenta_signos():
    assert radio.palabras("Box, box. Combustible.") == 3
    assert radio.palabras("Daño — a boxes.") == 3


def test_presupuestos():
    assert radio.PRESUPUESTO == {"critico": 6, "aviso": 9, "vuelta": 10,
                                 "respuesta": 14, "resumen": 25}


def test_recortar_deja_pasar_lo_que_cabe():
    assert radio.recortar("Sí, alcanza. Te sobran dos vueltas.", "respuesta") == \
        "Sí, alcanza. Te sobran dos vueltas."


def test_recortar_se_queda_con_la_primera_frase_completa():
    largo = ("Entra en la vuelta doce. Así sales por delante de Torres y tienes aire limpio "
             "para empujar durante el resto del stint sin problemas.")
    assert radio.recortar(largo, "respuesta") == "Entra en la vuelta doce."


def test_recortar_nunca_corta_a_mitad_de_frase():
    largo = ("Con el combustible que llevas y el consumo de las últimas vueltas deberías poder "
             "llegar al final sin parar, aunque conviene vigilarlo de cerca.")
    assert radio.recortar(largo, "respuesta") is None


def test_recortar_quita_markdown():
    assert radio.recortar("**Box** en esta vuelta.", "respuesta") == "Box en esta vuelta."


def test_recortar_vacio():
    assert radio.recortar("", "respuesta") is None


def test_cifras_inventadas():
    ctx = "Vas cuarto. Combustible para doce vueltas. Torres a ocho décimas."
    assert not radio.cifras_inventadas("Llegas, tienes para doce vueltas.", ctx)
    assert not radio.cifras_inventadas("Tienes para 12 vueltas.", ctx)
    assert radio.cifras_inventadas("Te quedan 9 vueltas.", ctx)
    assert radio.cifras_inventadas("Te quedan nueve vueltas.", ctx)
    assert not radio.cifras_inventadas("Una cosa: entra ya.", ctx)


# ─── Nivel de charla ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("args, sit", [
    (dict(), radio.LIBRE),
    (dict(rival_delante=0.8), radio.MINIMO),
    (dict(rival_detras=0.9), radio.MINIMO),
    (dict(trafico_delante=1.3, trafico_detras=1.4), radio.MINIMO),
    (dict(trafico_delante=1.3), radio.LIBRE),
    (dict(rival_delante=2.4), radio.MEDIO),
    (dict(primera_vuelta=True), radio.MEDIO),
    (dict(final=True), radio.MEDIO),
    (dict(rival_delante=5.0, rival_detras=8.0), radio.LIBRE),
])
def test_situacion(args, sit):
    assert radio.situacion(**args) == sit


def test_lo_critico_pasa_siempre():
    for sit, nivel in itertools.product((radio.LIBRE, radio.MEDIO, radio.MINIMO), radio.NIVELES):
        assert radio.permitido(radio.CRITICO, sit, nivel)


def test_permitido_por_situacion_y_nivel():
    assert radio.permitido(radio.IMPORTANTE, radio.MINIMO, "normal")
    assert not radio.permitido(radio.NORMAL, radio.MINIMO, "normal")
    assert radio.permitido(radio.NORMAL, radio.MEDIO, "normal")
    assert not radio.permitido(radio.DETALLE, radio.MEDIO, "entrenador")
    assert radio.permitido(radio.DETALLE, radio.LIBRE, "normal")
    assert not radio.permitido(radio.NORMAL, radio.LIBRE, "importante")
    assert radio.permitido(radio.IMPORTANTE, radio.LIBRE, "importante")


# ─── Memoria: no repetir ─────────────────────────────────────────────────────

def test_memoria_no_repite_el_mismo_nivel():
    m = radio.Memoria()
    assert m.decir("fuel", 1, ahora=0, rearme=600)
    assert not m.decir("fuel", 1, ahora=60, rearme=600)
    assert not m.decir("fuel", 1, ahora=599, rearme=600)


def test_memoria_repite_si_empeora_o_pasa_mucho():
    m = radio.Memoria()
    assert m.decir("fuel", 1, ahora=0, rearme=600)
    assert m.decir("fuel", 2, ahora=30, rearme=600)        # peor
    assert not m.decir("fuel", 1, ahora=40, rearme=600)    # mejor que lo dicho
    assert m.decir("fuel", 2, ahora=700, rearme=600)       # mucho después


def test_memoria_ya_esta_bien_una_sola_vez():
    m = radio.Memoria()
    m.decir("gomas", 2, ahora=0, rearme=100)
    assert m.resuelto("gomas", critico=2)
    assert not m.resuelto("gomas", critico=2)


def test_memoria_no_anuncia_normalidad_de_algo_menor():
    m = radio.Memoria()
    m.decir("gomas", 1, ahora=0, rearme=100)
    assert not m.resuelto("gomas", critico=2)


def test_memoria_reset():
    m = radio.Memoria()
    m.decir("fuel", 1, ahora=0, rearme=600)
    m.reset()
    assert m.decir("fuel", 1, ahora=1, rearme=600)


def test_variantes_no_repiten_la_ultima():
    m = radio.Memoria()
    anterior = None
    for _ in range(12):
        texto = m.frase("combustible_critico")
        assert texto != anterior
        anterior = texto


def test_cada_aviso_tiene_dos_o_tres_variantes():
    for clave, variantes in radio.FRASES.items():
        assert 2 <= len(variantes) <= 3, clave


# ─── Combustible: la conclusión ──────────────────────────────────────────────

def test_vueltas_restantes_a_media_vuelta_cuenta_solo_lo_que_queda():
    # a 66 % de la vuelta y con 6,88 vueltas de reloj: el resto de esta y 7 más
    faltan = radio.vueltas_restantes(2, 1_059_000, 153_935, avance=0.66)
    assert faltan == pytest.approx(7.34, abs=0.01)
    # recién cruzada meta no cambia
    assert radio.vueltas_restantes(2, 1_059_000, 153_935, avance=0.0) == 7


def test_critico_de_combustible_no_dice_que_ya_no_queda():
    assert all("Sin combustible" not in f for f in radio.FRASES["combustible_critico"])


def test_vueltas_restantes_solo_con_carrera_por_tiempo():
    assert radio.vueltas_restantes(2, 600_000, 150_000) == 5     # 10 min, 2:30
    assert radio.vueltas_restantes(2, -1, 150_000) is None       # por vueltas
    assert radio.vueltas_restantes(0, 600_000, 150_000) is None  # práctica
    assert radio.vueltas_restantes(2, 600_000, 0) is None


@pytest.mark.parametrize("tengo, faltan, estado", [
    (0.0, 5, "sin_dato"), (8.0, None, "autonomia"), (8.0, 5, "llega"),
    (5.4, 5, "justo"), (4.6, 5, "ahorra"), (2.0, 5, "falta"),
])
def test_estado_combustible(tengo, faltan, estado):
    assert radio.estado_combustible(tengo, faltan) == estado


# ─── Gomas por eje, lado y estado ────────────────────────────────────────────

@pytest.mark.parametrize("temps, estado, sujeto", [
    ((85, 85, 85, 85), "bien", "Gomas"),
    ((60, 60, 60, 60), "frias", "Gomas"),
    ((85, 85, 99, 98), "calientes", "Traseras"),
    ((99, 98, 85, 85), "calientes", "Delanteras"),
    ((99, 85, 98, 85), "calientes", "Izquierdas"),
    ((85, 99, 85, 98), "calientes", "Derechas"),
    ((85, 85, 99, 85), "calientes", "Trasera izquierda"),
    ((99, 99, 99, 85), "calientes", "Gomas"),
    ((85, 85, 110, 99), "limite", "Trasera izquierda"),
])
def test_estado_gomas(temps, estado, sujeto):
    assert radio.estado_gomas(temps, 75, 95) == (estado, sujeto)


def test_sin_temperaturas_no_hay_estado():
    assert radio.estado_gomas((0, 0, 0, 0), 75, 95) == ("sin_dato", "Gomas")


# ─── Avisos: presupuesto en todas las combinaciones ──────────────────────────

NOMBRES = ["Perez", "Verstappen", "El de delante", "El de atrás", ""]
GAPS = [0.05, 0.3, 0.8, 1.0, 1.4, 2.0, 3.7, 4.9, 12.0]
TIEMPOS = [59_000, 71_234, 102_600, 153_935, 119_960, 437_777, 0]
TEMPS = [0, 40, 60, 85, 97, 112]


def _cabe(texto, tipo):
    assert texto and texto.strip()
    assert radio.palabras(texto) <= radio.PRESUPUESTO[tipo], f"{tipo}: {texto!r}"
    assert not any(c.isdigit() for c in texto), f"cifras sin decir: {texto!r}"


def test_presupuesto_de_todas_las_frases_fijas():
    datos = dict(n="dos", sujeto="Trasera izquierda", zona="izquierda", rueda="delante izquierda",
                 a="al puesto once")
    for clave, variantes in radio.FRASES.items():
        tipo = "critico" if clave in radio.CLAVES_CRITICAS else "aviso"
        for v in variantes:
            _cabe(v.format(**datos), tipo)


def test_presupuesto_aviso_combustible():
    m = radio.Memoria()
    for tengo, faltan in itertools.product([0.0, 0.4, 1.0, 1.8, 2.5, 3.4, 8.0, 30.0],
                                           [None, 1, 3, 9, 40]):
        a = radio.aviso_combustible(m, tengo, faltan, ahora=0)
        m.reset()
        if a:
            _cabe(a.texto, "critico" if a.importancia == radio.CRITICO else "aviso")


def test_aviso_combustible_calla_si_llega():
    assert radio.aviso_combustible(radio.Memoria(), 3.0, 1, ahora=0) is None


def test_aviso_combustible_avisa_sin_saber_la_duracion():
    a = radio.aviso_combustible(radio.Memoria(), 3.2, None, ahora=0)
    assert a.importancia == radio.IMPORTANTE and "tres" in a.texto


def test_aviso_combustible_critico():
    a = radio.aviso_combustible(radio.Memoria(), 1.4, None, ahora=0)
    assert a.importancia == radio.CRITICO


def test_combustible_recuperado_tras_repostar_una_vez():
    m = radio.Memoria()
    radio.aviso_combustible(m, 1.4, None, ahora=0)
    a = radio.aviso_combustible(m, 20.0, None, ahora=60)
    assert a and "bien" in a.texto.lower()
    assert radio.aviso_combustible(m, 19.0, None, ahora=70) is None


def test_presupuesto_aviso_gomas():
    for temps in itertools.product(TEMPS, repeat=4):
        a = radio.aviso_gomas(radio.Memoria(), temps, 75, 95, ahora=0)
        if a:
            _cabe(a.texto, "critico" if a.importancia == radio.CRITICO else "aviso")
            assert "grados" not in a.texto


def test_gomas_no_repite_y_avisa_al_normalizar():
    m = radio.Memoria()
    assert radio.aviso_gomas(m, (85, 85, 112, 111), 75, 95, ahora=0)
    assert radio.aviso_gomas(m, (85, 85, 113, 111), 75, 95, ahora=30) is None
    ok = radio.aviso_gomas(m, (85, 85, 90, 90), 75, 95, ahora=60)
    assert ok and "bien" in ok.texto.lower()


def test_presupuesto_aviso_dano():
    for zona, veredicto, choque in itertools.product(radio.ZONAS_DANO, ("box", "seguir", "leve"),
                                                     (True, False)):
        a = radio.aviso_dano(radio.Memoria(), zona, veredicto, choque=choque)
        _cabe(a.texto, "critico" if veredicto == "box" else "aviso")
        assert ("box" in a.texto.lower()) == (veredicto == "box")


def test_dano_que_sigue_igual_no_se_repite_pero_un_golpe_nuevo_si():
    m = radio.Memoria()
    assert radio.aviso_dano(m, "delante", "seguir", choque=True, ahora=0)
    assert radio.aviso_dano(m, "delante", "seguir", choque=False, ahora=60) is None
    assert radio.aviso_dano(m, "delante", "box", choque=False, ahora=70)       # empeoró
    assert radio.aviso_dano(m, "centro", "box", choque=True, ahora=80)         # golpe nuevo
    assert radio.dano_reparado(m)
    assert radio.dano_reparado(m) is None


def test_lo_que_la_situacion_calla_no_queda_como_dicho():
    m = radio.Memoria()
    assert radio.aviso_gomas(m, (85, 85, 99, 99), 75, 95, ahora=0, pasa=lambda _i: False) is None
    assert radio.aviso_gomas(m, (85, 85, 99, 99), 75, 95, ahora=1)


def test_presupuesto_bloqueo():
    m = radio.Memoria()
    for rueda in radio.RUEDAS:
        a = radio.aviso_bloqueo(m, rueda, ahora=0)
        m.reset()
        _cabe(a.texto, "aviso")


# ─── Fin de vuelta ───────────────────────────────────────────────────────────

def _vuelta(**kw):
    base = dict(sesion=2, vuelta=2, tiempo_ms=102_600, mejor_previo_ms=102_000, mejor_ms=102_000,
                posicion=3, posicion_dicha=3, rivales=[], deltas=None, deltas_previos=None,
                tiempos=[102_500, 102_600], nivel="normal", cada=3)
    base.update(kw)
    return radio.fin_de_vuelta(**base)


def test_vuelta_normal_en_silencio():
    assert _vuelta() == []


def test_record():
    a = _vuelta(tiempo_ms=101_000, mejor_previo_ms=102_000, mejor_ms=101_000)[0]
    assert "Cuarenta y uno cero" in a.texto


def test_cambio_de_posicion():
    a = _vuelta(posicion=2, posicion_dicha=3)[0]
    assert "segundo" in a.texto


def test_rival_que_se_acerca():
    a = _vuelta(rivales=[radio.Rival("Perez", 0.8, -0.5, delante=False)])[0]
    assert "Perez" in a.texto and "ocho décimas" in a.texto


def test_amenaza_por_detras_se_dice_aun_con_el_rival_encima():
    a = _vuelta(rivales=[radio.Rival("Perez", 0.8, -0.5, delante=False)])[0]
    assert radio.permitido(a.importancia, radio.MINIMO, "normal")


def test_record_con_nombre_empieza_el_tiempo_en_mayuscula():
    a = _vuelta(vuelta=1, tiempo_ms=101_000, mejor_previo_ms=102_000, mejor_ms=101_000)[0]
    assert a.texto == "¡Récord, Julián! Cuarenta y uno cero."


def test_gomas_al_limite_no_se_repiten_antes_de_dos_vueltas():
    m, temps = radio.Memoria(), (85, 85, 110, 110)
    assert radio.aviso_gomas(m, temps, 75, 95, 0.0) is not None
    assert radio.aviso_gomas(m, temps, 75, 95, 250.0) is None


def test_rival_estable_no_se_dice():
    assert _vuelta(rivales=[radio.Rival("Perez", 0.8, -0.1, delante=False)]) == []


def test_sector_solo_si_es_un_patron():
    una = _vuelta(deltas=[0, 320, 0], deltas_previos=[0, 0, 0])
    assert una == []
    dos = _vuelta(deltas=[0, 320, 0], deltas_previos=[10, 340, 0])
    assert "tres décimas en el dos" in dos[0].texto


def test_entrenador_dice_la_curva_donde_pierde():
    textos = [a.texto for a in _vuelta(zona=("Pouhon y sector medio", 0.42), nivel="entrenador",
                                       cada=99)]
    assert "Pierdes cuatro décimas en Pouhon y sector medio." in textos
    assert _vuelta(zona=("Pouhon", 0.42)) == []


def test_entrenador_dice_el_sector_a_la_primera():
    textos = [a.texto for a in _vuelta(deltas=[0, 0, 210], nivel="entrenador", cada=99)]
    assert any("en el tres" in t for t in textos)


def test_ritmo_cayendo_varias_vueltas():
    textos = [a.texto for a in _vuelta(tiempos=[102_000, 102_300, 102_700, 103_100])]
    assert any("ritmo" in t.lower() for t in textos)


def test_tiempo_cada_tres_vueltas():
    assert _vuelta(vuelta=2) == []
    a = _vuelta(vuelta=3)[0]
    assert a.texto == "Cuarenta y dos seis." and a.importancia == radio.DETALLE


def test_solo_lo_importante_no_da_tiempos():
    assert _vuelta(vuelta=3, nivel="importante") == []


def test_entrenador_da_el_tiempo_cada_vuelta():
    assert _vuelta(vuelta=2, nivel="entrenador")


def test_clasificacion_siempre_tiempo_y_diferencia():
    a = _vuelta(sesion=1, vuelta=2)[0]
    assert a.texto == "Cuarenta y dos seis. A seis décimas."


def test_nunca_consumo_ni_temperatura():
    for a in _vuelta(vuelta=3, deltas=[900, 0, 0], deltas_previos=[900, 0, 0]):
        assert not any(p in a.texto.lower() for p in ("consumo", "litro", "grados", "neum"))


def test_presupuesto_fin_de_vuelta():
    rivales = [[], [radio.Rival("Verstappen", 0.8, -0.5, False)],
               [radio.Rival("El de atrás", 1.4, -0.4, False)],
               [radio.Rival("El de delante", 4.9, -0.9, True)],
               [radio.Rival("Verstappen", 1.4, 0.9, True)],
               [radio.Rival("El de atrás", 3.7, 0.9, False)]]
    for sesion, t, prev, pos, riv, deltas, nivel in itertools.product(
            (0, 1, 2, 3), TIEMPOS, TIEMPOS, (1, 2, 11, 24), rivales,
            (None, [400, 1400, 12_400]), radio.NIVELES):
        for a in radio.fin_de_vuelta(
                sesion=sesion, vuelta=3, tiempo_ms=t, mejor_previo_ms=prev, mejor_ms=prev,
                posicion=pos, posicion_dicha=5, rivales=riv, deltas=deltas, deltas_previos=deltas,
                tiempos=[t - 900, t - 600, t - 300, t], nivel=nivel, cada=3):
            _cabe(a.texto, "vuelta")


# ─── Respuestas a preguntas ──────────────────────────────────────────────────

def _foto(**kw):
    base = dict(posicion=4, coches=11, sesion=2, delante=radio.Rival("Torres", 0.8, -0.3, True),
                detras=radio.Rival("Perez", 2.4, 0.0, False), litros=12.0, vueltas_comb=8.4,
                consumo=2.7, restantes=None, temps=(85, 85, 99, 98), rango=(75, 95),
                desgaste=96.0, danos=(0, 0, 0, 0, 0), deltas=[0, 320, 40])
    base.update(kw)
    return radio.Foto(**base)


KINDS = ("fuel", "gap", "pos", "tyres", "damage", "pit", "sector", "status", "setup", "free")


def test_combustible_responde_primero():
    r = radio.responder("fuel", _foto(restantes=5))
    assert r.texto.startswith("Sí, alcanza.") and "tres vueltas" in r.texto


def test_combustible_no_alcanza():
    r = radio.responder("fuel", _foto(vueltas_comb=3.0, restantes=5))
    assert r.texto.startswith("No alcanza.")


def test_combustible_sin_saber_la_duracion():
    assert radio.responder("fuel", _foto()).texto == "Para ocho vueltas."


def test_gomas_sin_grados_salvo_que_los_pida():
    assert radio.responder("tyres", _foto()).texto == "Traseras calientes. Delanteras bien."
    con = radio.responder("tyres", _foto(), pide_grados=True).texto
    assert "grados" in con and "noventa y nueve" in con


def test_estado_da_posicion_gap_y_un_problema():
    assert radio.responder("status", _foto()).texto == \
        "Cuarto. Torres a ocho décimas. Traseras calientes."
    limpio = radio.responder("status", _foto(temps=(85, 85, 85, 85))).texto
    assert limpio == "Cuarto. Torres a ocho décimas."
    grave = radio.responder("status", _foto(danos=(70, 0, 0, 0, 0))).texto
    assert "boxes" in grave and "calientes" not in grave


def test_toda_respuesta_tiene_detalle():
    for kind in KINDS:
        r = radio.responder(kind, _foto())
        assert r.detalle and r.detalle != r.texto, kind


def test_presupuesto_de_respuestas():
    rival = [None, radio.Rival("Verstappen", 0.05, -0.5, True),
             radio.Rival("El de delante", 12.4, 0.9, True)]
    for (kind, pos, riv, comb, rest, temps, danos, deltas) in itertools.product(
            KINDS, (0, 1, 4, 24), rival, (0.0, 0.6, 2.4, 30.0), (None, 1, 25),
            ((0, 0, 0, 0), (60, 60, 60, 60), (85, 85, 112, 85), (99, 85, 99, 85)),
            ((0, 0, 0, 0, 0), (40, 0, 0, 0, 0), (70, 70, 70, 70, 70)),
            (None, [0, 0, 0], [12_400, 40, 0])):
        detras = riv and radio.Rival(riv.nombre, riv.gap, riv.cambio, False)
        f = _foto(posicion=pos, delante=riv, detras=detras, vueltas_comb=comb, restantes=rest,
                  temps=temps, danos=danos, deltas=deltas, litros=comb * 2.7)
        for grados in (False, True):
            r = radio.responder(kind, f, pide_grados=grados)
            _cabe(r.texto, "respuesta")
            _cabe(r.detalle, "resumen")


# ─── Briefing y debrief ──────────────────────────────────────────────────────

def test_briefing_zona_debil():
    t = radio.briefing({"recurring_weak_zones": ["La Source", "Pouhon y sector medio"]})
    assert "Pouhon y sector medio" in t


def test_briefing_sin_nada_que_decir():
    assert radio.briefing({}) == ""
    assert radio.briefing({"recurring_weak_zones": ["zona del 35-40% del circuito"]}) == ""


def test_briefing_combustible():
    assert "alcanza" in radio.briefing({}, vueltas_comb=20.0, restantes=10).lower()
    assert "no alcanza" in radio.briefing({}, vueltas_comb=6.0, restantes=10).lower()


def test_briefing_patron_de_manejo():
    t = radio.briefing({"recent_sessions": [{"lockups": 3, "off_track": 0}]})
    assert "bloqueo" in t.lower() or "bloqueas" in t.lower()


def test_debrief():
    t = radio.debrief(posicion=2, zona="Pouhon y sector medio", perdida_s=0.42)
    assert t.startswith("Terminas segundo.") and "Pouhon" in t and "cuatro décimas" in t
    assert radio.debrief(posicion=1) == "Ganaste. Buena carrera, Julián."


def test_presupuesto_briefing_y_debrief():
    zonas = ["", "La Source", "Variante del Rettifilo (chicane 1)", "Maggots, Becketts y Chapel",
             "zona del 35-40% del circuito"]
    for zona, comb, rest in itertools.product(zonas, (0.0, 3.0, 40.0), (None, 12)):
        t = radio.briefing({"recurring_weak_zones": [zona] if zona else []}, comb, rest)
        if t:
            _cabe(t, "resumen")
    for pos, zona, perdida, caida in itertools.product(
            (0, 1, 2, 24), zonas, (0.0, 0.1, 1.4, 12.4), (0.0, 0.9)):
        _cabe(radio.debrief(pos, zona, perdida, caida), "resumen")


# ─── Comandos de voz ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto, orden", [
    ("habla menos", "menos"), ("Habla un poco menos, por favor.", "menos"),
    ("habla más", "mas"), ("solo lo importante", "importante"),
    ("Dime solo lo importante", "importante"), ("modo entrenador", "entrenador"),
    ("modo normal", "normal"), ("habla normal", "normal"),
    ("dame detalles", "detalle"), ("más detalle", "detalle"), ("Dame más detalles.", "detalle"),
])
def test_comando(texto, orden):
    assert radio.comando(texto) == orden


@pytest.mark.parametrize("texto", [
    "¿habla menos el de atrás?", "no es lo importante ahora", "más detalle del combustible no",
    "habla", "cuánto es lo más importante de la frenada", "modo gap", "estado",
])
def test_comando_sin_falsos_positivos(texto):
    assert radio.comando(texto) is None


def test_subir_y_bajar_nivel():
    assert radio.ajustar_nivel("entrenador", "menos") == "normal"
    assert radio.ajustar_nivel("importante", "menos") == "importante"
    assert radio.ajustar_nivel("importante", "mas") == "normal"
    assert radio.ajustar_nivel("normal", "entrenador") == "entrenador"
    assert radio.ajustar_nivel("normal", "importante") == "importante"


# ─── Elegir UNO al cruzar meta, sin repetirse ────────────────────────────────

def _elegir(m, ahora, pasa=lambda _i: True, **kw):
    return radio.elegir(m, _vuelta(**kw), ahora, pasa)


def test_el_mismo_sector_no_se_repite_cada_vuelta():
    m = radio.Memoria()
    mala = dict(deltas=[0, 320, 0], deltas_previos=[0, 330, 0])
    assert _elegir(m, 0, **mala).texto == "Pierdes tres décimas en el dos."
    assert _elegir(m, 150, **mala) is None
    assert _elegir(m, 300, deltas=[0, 900, 0], deltas_previos=[0, 330, 0])     # empeoró
    assert _elegir(m, 900, **mala)                                             # mucho después


def test_elegir_da_uno_solo_y_salta_lo_que_no_cabe_ahora():
    kw = dict(vuelta=3, posicion=2, posicion_dicha=3)
    assert _elegir(radio.Memoria(), 0, **kw).texto == "Ahora segundo."
    solo_detalle = lambda i: i >= radio.DETALLE
    assert _elegir(radio.Memoria(), 0, pasa=solo_detalle, **kw).clave == "tiempo"
    assert _elegir(radio.Memoria(), 0, pasa=lambda _i: False, **kw) is None


# ═══ Integración con engineer.py ════════════════════════════════════════════

@pytest.fixture
def pista(eng, spoken, monkeypatch):
    """Carrera en curso, en recta, con el LLM contado y sin red."""
    eng._alert_times.clear()
    eng._deferred_msgs.clear()
    eng._lap_history.clear()
    eng._reset_zone_state()
    eng._reset_sector_state()
    llm: list = []
    monkeypatch.setattr(eng, "_groq", lambda p, **k: llm.append(p) or "")
    monkeypatch.setattr(eng, "_connected", True)
    monkeypatch.setattr(eng, "_muted", False)
    monkeypatch.setattr(eng, "_gap_mode", False)
    monkeypatch.setattr(eng, "_prev_position", -1)
    monkeypatch.setattr(eng, "_prev_best_lap_ms", 0.0)
    monkeypatch.setattr(eng, "_prev_dmg_max", 0.0)
    monkeypatch.setattr(eng, "_in_corner", lambda: False)
    monkeypatch.setattr(eng._corner_map, "clear_ahead_m", lambda *a: float("inf"))
    monkeypatch.setattr(eng, "_parse_tyre_range", lambda car: (75.0, 95.0))
    t = eng.Telemetry(speed=180, spline=0.30, track_len=7000, position=4, cars=11, lap=4,
                      session=2, track="spa", fuel=20.0, fuel_laps=12.0)
    t.tyre_fl = t.tyre_fr = t.tyre_rl = t.tyre_rr = 85.0
    monkeypatch.setattr(eng, "_current", t)

    class P:
        pass
    p = P()
    p.eng, p.t, p.llm, p.spoken = eng, t, llm, spoken
    p.dicho = lambda: [x for _, x in spoken]
    yield p
    eng._deferred_msgs.clear()


def _car(race_pos, spline, speed=180, nombre="Torres", idx=None):
    return {"idx": idx or race_pos, "race_pos": race_pos, "spline": spline, "speed": speed,
            "driver_name": nombre}


def test_vuelta_normal_no_habla_ni_llama_al_llm(pista):
    pista.eng._announce_lap(1, 153_000, 2.7, 4)
    pista.eng._announce_lap(2, 153_500, 2.7, 4)
    assert pista.dicho() == [] and pista.llm == []


def test_record_sin_llm(pista):
    pista.eng._announce_lap(1, 153_935, 2.7, 4)
    pista.eng._announce_lap(2, 152_600, 2.7, 4)
    assert len(pista.dicho()) == 1 and "Treinta y dos seis" in pista.dicho()[0]
    assert pista.llm == []


def test_rival_a_menos_de_un_segundo_calla_lo_normal_pero_no_lo_importante(pista):
    pista.t.cars_data = [_car(3, 0.3040)]          # 28 m a 180 km/h = 0,6 s
    pista.t.tyre_rl = pista.t.tyre_rr = 99.0
    pista.t.fuel_laps = 3.2
    pista.eng._check_proactive_alerts()
    assert pista.dicho() == ["Combustible para tres vueltas. Piensa en la parada."]
    pista.t.cars_data = []                         # aire limpio: ahora sí
    pista.eng._check_proactive_alerts()
    assert "Traseras calientes. Suave a la salida." in pista.dicho()


def test_solo_lo_importante_calla_gomas_calientes(pista, monkeypatch):
    monkeypatch.setattr(pista.eng, "_nivel_radio", "importante")
    pista.t.tyre_rl = pista.t.tyre_rr = 99.0
    pista.eng._check_proactive_alerts()
    assert pista.dicho() == []


def test_alertas_no_se_repiten(pista):
    pista.t.fuel_laps = 3.2
    pista.t.tyre_rl = pista.t.tyre_rr = 99.0
    for _ in range(10):
        pista.eng._check_proactive_alerts()
    assert len(pista.dicho()) == 2


@pytest.mark.parametrize("nivel, habla", [("normal", False), ("entrenador", True)])
def test_salida_de_pista_solo_en_modo_entrenador(pista, monkeypatch, nivel, habla):
    monkeypatch.setattr(pista.eng, "_nivel_radio", nivel)
    monkeypatch.setattr(pista.eng, "_was_off_track", False)
    pista.t.tyres_out = 3
    pista.eng._check_fast_alerts(pista.t, "SHM")
    assert bool(pista.dicho()) == habla


def test_bloqueo_dice_la_rueda(pista):
    pista.t.brake, pista.t.slip_fl = 0.8, 9.0
    pista.eng._check_fast_alerts(pista.t, "SHM")
    assert pista.dicho() == ["Bloqueas delante izquierda."]


def test_briefing_sin_llm_y_sin_inventar_presiones(pista, monkeypatch):
    monkeypatch.setattr(pista.eng.victor_memory, "load",
                        lambda: {"spa::": {"recurring_weak_zones": ["La Source"]}})
    pista.eng._session_briefing(pista.t)
    assert pista.dicho() == ["Ojo en La Source: ahí sueles perder tiempo."]
    assert pista.llm == []


def test_debrief_sin_llm(pista, monkeypatch):
    guardado = {}
    monkeypatch.setattr(pista.eng.victor_memory, "record_debrief",
                        lambda *a, **k: guardado.update(k))
    laps = [pista.eng.LapRecord(lap=i, time_ms=153_000, fuel_used=2.7, pos=2) for i in (1, 2, 3)]
    pista.eng._post_race_debrief(pista.t, laps)
    assert pista.dicho() == ["Terminas segundo. Buena carrera."]
    assert guardado["debrief_note"] == pista.dicho()[0] and pista.llm == []


@pytest.fixture
def voz(pista, tmp_path, monkeypatch):
    def run(texto):
        wav = tmp_path / "rec.wav"
        wav.write_bytes(b"")
        monkeypatch.setattr(pista.eng, "_transcribe", lambda p: f"Victor, {texto}")
        pista.spoken.clear()
        pista.eng._handle_voice(str(wav))
        return pista.dicho()
    pista.di = run
    return pista


@pytest.mark.parametrize("pregunta", [
    "¿cuánto combustible me queda?", "¿cómo están las gomas?", "¿tengo daños?",
    "¿en qué posición voy?", "¿a cuánto está el de adelante?", "estado", "¿dónde pierdo?"])
def test_preguntas_de_datos_no_van_al_llm(voz, pregunta):
    out = voz.di(pregunta)
    assert len(out) == 1 and radio.palabras(out[0]) <= 14
    assert voz.llm == []


def test_grados_solo_si_los_pide(voz):
    assert voz.di("¿cómo están las gomas?") == ["Gomas bien."]
    assert "grados" in voz.di("¿cuántos grados tienen las gomas?")[0]


def test_mas_detalle_amplia_la_ultima_respuesta(voz):
    corto = voz.di("¿cuánto combustible me queda?")[0]
    largo = voz.di("más detalle")[0]
    assert largo != corto and "litros" in largo


def test_comandos_de_nivel(voz):
    eng = voz.eng
    voz.di("habla menos")
    assert eng._nivel_radio == "importante"
    voz.di("habla más")
    assert eng._nivel_radio == "normal"
    voz.di("modo entrenador")
    assert eng._nivel_radio == "entrenador"
    voz.di("solo lo importante")
    assert eng._nivel_radio == "importante" and eng._muted is False


def test_respuesta_larga_del_llm_se_recorta(voz, monkeypatch):
    largo = ("Aguanta dos vueltas más. Después entra y monta gomas nuevas para el final "
             "porque así llegas con margen de sobra.")
    monkeypatch.setattr(voz.eng, "_groq", lambda p, **k: largo)
    voz.t.fuel_laps = 2.0
    assert voz.di("¿qué estrategia hacemos?") == ["Aguanta dos vueltas más."]
    assert "gomas nuevas" in voz.di("dame detalles")[0]


def test_si_no_cabe_ni_una_frase_va_la_version_determinista(voz, monkeypatch):
    monkeypatch.setattr(voz.eng, "_groq",
                        lambda p, **k: "Yo " + "creo que " * 20 + "deberías parar.")
    assert voz.di("¿entro a boxes?") == ["No hace falta parar por combustible."] \
        or voz.di("¿entro a boxes?") == ["Tienes combustible para doce vueltas."]


def test_cifra_inventada_por_el_llm_no_se_dice(voz, monkeypatch):
    monkeypatch.setattr(voz.eng, "_groq", lambda p, **k: "Entra en la vuelta 27.")
    assert "27" not in voz.di("¿qué estrategia hacemos?")[0]


def test_el_contexto_del_llm_lleva_conclusiones(voz):
    voz.di("cuéntame algo del coche")
    prompt = voz.llm[-1]
    assert "Combustible: Para doce vueltas." in prompt and "Gomas: Gomas bien." in prompt
    assert "°C" not in prompt and "85" not in prompt


def test_system_prompt_corto_y_con_las_reglas(eng):
    assert radio.palabras(eng._SYSTEM) < 320
    for regla in ("NUNCA INVENTES DATOS", "Julián", "MANDO"):
        assert regla in eng._SYSTEM


def test_mientras_habla_el_piloto_lo_no_urgente_espera(pista):
    pista.eng._pilot_talking.set()
    pista.eng._say("Gomas bien otra vez.", priority=2)
    pista.eng._say("Box, box. Combustible.", priority=1)
    assert pista.dicho() == ["Box, box. Combustible."]
    assert [m[1] for m in pista.eng._deferred_msgs] == ["Gomas bien otra vez."]
