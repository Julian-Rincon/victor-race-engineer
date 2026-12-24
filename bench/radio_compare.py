#!/usr/bin/env python3
"""Antes/después de la radio: la misma carrera simulada en dos versiones.

    python3 bench/radio_compare.py            # usa las respuestas del LLM ya guardadas
    python3 bench/radio_compare.py --llm      # llama al LLM solo por lo que falte (máx. 15)

Carrera de 10 vueltas en Spa con los mismos eventos para las dos versiones. La
anterior se saca de git (--ref, por defecto main) a una carpeta temporal y cada
versión corre en su propio proceso, con reloj simulado. No abre el juego ni
reproduce audio: los segundos hablados salen de sintetizar con Piper en CPU y
contar muestras (o de victor_corner.speech_seconds si no hay voz).

El spotter no se simula: es igual en las dos versiones.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AQUI = Path(__file__).resolve()
RAIZ = AQUI.parents[1]
MAX_LLAMADAS = 15
PISTA, COCHE = "spa", "ks_mclaren_650_gt3"
LARGO_M = 7004
VEL = 200.0
CONSUMO = 2.7
LOG = "carrera-spa-2026-11-06.log"

# ─── Guion de la carrera ─────────────────────────────────────────────────────
# (tiempo_ms, posición, rival delante (nombre, gap), rival detrás (nombre, gap))
VUELTAS = [
    (153935, 2, ("Torres", 0.5), ("Perez", 1.8)),
    (156243, 1, None, ("Torres", 1.4)),
    (154800, 1, None, ("Torres", 0.9)),
    (153600, 1, None, ("Torres", 0.7)),
    (154100, 2, ("Torres", 0.4), ("Perez", 2.5)),
    (154900, 2, ("Torres", 0.9), ("Perez", 1.9)),
    (155200, 2, ("Torres", 1.6), ("Perez", 1.3)),
    (155600, 4, ("Perez", 0.8), ("Lopez", 2.2)),
    (154000, 3, ("Torres", 2.1), ("Perez", 0.9)),
    (153400, 3, ("Torres", 1.2), ("Perez", 1.6)),
]
GOMAS = [  # (FL, FR, RL, RR) al empezar cada vuelta
    (57, 58, 57, 59), (72, 73, 74, 75), (82, 83, 85, 86), (84, 85, 88, 89),
    (86, 87, 99, 100), (85, 86, 98, 99), (84, 85, 92, 93), (84, 85, 90, 91),
    (85, 86, 91, 92), (85, 86, 90, 91),
]
DANO_V1 = (26.0, 29.0, 30.0, 11.0, 0.0)  # el golpe del log
SALIDAS = {3, 5}          # vueltas con una salida de pista
BLOQUEOS = {4}            # vueltas con bloqueo delantero izquierdo
PREGUNTAS = {
    3: "Victor, ¿cómo voy de combustible?",
    5: "Victor, ¿qué tal las gomas?",
    6: "Victor, ¿a cuánto está el de delante?",
    9: "Victor, ¿qué hago ahora?",
}


# Respuestas reales de la versión anterior, copiadas del log de la carrera: no
# cuestan llamadas. Orden de llamada: briefing, vuelta 1, vuelta 2.
DEL_LOG = {
    "antes:1": "Ajusta el alerón trasero a posición media‑alta (≈70 % del rango) y pon 28 psi "
               "delante y 29 psi atrás para mantener el rango óptimo de 75‑95 °C. Con 26 L a "
               "2,7 L/vuelta tienes suficiente combustible y los Hard son el compuesto correcto "
               "para la pista seca.",
    "antes:2": "Vuelta 1, 153.935 s, segundo puesto, a 0.5 s del líder. Mantén ritmo constante, "
               "frena progresivo y temprano, y protege los neumáticos para la siguiente vuelta. "
               "¡Así se hace, Julián, récord personal y estamos a un paso del podio!",
    "antes:3": "Vuelta 2, 156.243 s, liderando. Conserva el ritmo, frena progresivo y temprano "
               "y mantén la presión de los neumáticos para la próxima vuelta.",
}


# ─── Un lado (proceso hijo) ──────────────────────────────────────────────────
class Reloj:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class Llm:
    """Respuestas guardadas; con permiso, llama al LLM y guarda. Nunca manda el
    nombre del piloto a un servicio externo."""

    def __init__(self, cerebro, cache: Path, lado: str, llamar: bool):
        self.real = cerebro.complete
        self.cache, self.lado, self.llamar, self.n = cache, lado, llamar, 0

    def __call__(self, system, messages, max_tokens=110, timeout=10.0, allow_local=True):
        def anonimo(s):
            return s.replace("Julián", "Piloto").replace("Julian", "Piloto")

        self.n += 1
        clave = f"{self.lado}:{self.n}"
        datos = json.loads(self.cache.read_text()) if self.cache.exists() else {}
        if clave in DEL_LOG:
            return DEL_LOG[clave]
        if clave not in datos:
            if not self.llamar or len(datos) >= MAX_LLAMADAS:
                return ""
            time.sleep(12)   # las keys gratuitas tienen límite por minuto
            msgs = [{**m, "content": anonimo(m["content"])} for m in messages]
            datos[clave] = self.real(anonimo(system), msgs, max_tokens=max_tokens,
                                     timeout=20.0, allow_local=False) or ""
            self.cache.write_text(json.dumps(datos, indent=1, ensure_ascii=False) + "\n")
        return datos[clave]


def cargar(src: Path, tmp: Path, reloj: Reloj):
    sys.path.insert(0, str(src))
    import victor_config as cfg
    cfg.DRIVER_MEMORY_PATH = tmp / "driver_memory.json"
    cfg.DRIVER_MEMORY_PATH.write_text(json.dumps({
        f"{PISTA}::{COCHE}": {"best_lap_ms": 153500, "recurring_weak_zones": ["Pouhon"]}}))
    import engineer as eng
    time.time = reloj
    # La app lee la base de coches al arrancar; sin ella el rango de gomas es el de calle.
    eng._car_db = eng._build_car_db() or {COCHE: {}}
    eng._connected = True
    eng._tts_busy.clear()
    return eng


class Voz:
    """Segundos que tarda en decirse un texto."""

    def __init__(self, eng, modelo: Path | None):
        self.eng, self.piper = eng, None
        if modelo and modelo.exists():
            from piper.voice import PiperVoice
            self.piper = PiperVoice.load(str(modelo))

    @property
    def medida(self) -> str:
        return "Piper en CPU" if self.piper else "victor_corner.speech_seconds (estimado)"

    def segundos(self, texto: str) -> float:
        if not self.piper:
            return self.eng.victor_corner.speech_seconds(texto)
        trozos = list(self.piper.synthesize(self.eng._speakable(texto)))
        return sum(len(c.audio_int16_bytes) // 2 for c in trozos) / trozos[0].sample_rate


def coche(idx, pos, nombre, gap, delante, mi_spline):
    d = gap * (VEL / 3.6) / LARGO_M
    return {"idx": idx, "race_pos": pos, "driver_name": nombre,
            "spline": (mi_spline + (d if delante else -d)) % 1.0, "speed": VEL}


class Carrera:
    def __init__(self, eng, reloj):
        self.eng, self.reloj = eng, reloj
        self.dicho: list[tuple[int, str]] = []
        self.vuelta = 0
        eng._say = lambda text, priority=2, ttl=None, **_: self.dicho.append((self.vuelta, text.strip()))

    def base(self, **cambios):
        e = self.eng
        t = e.Telemetry(
            speed=VEL, status=2, session=2, track=PISTA, car=COCHE, tyre_compound="Hard",
            cars=8, spline=0.5, track_len=LARGO_M, fuel=26.0, fuel_laps=26.0 / CONSUMO,
            position=2, time_left=9.5 * 154_800.0,
            tyre_fl=85, tyre_fr=85, tyre_rl=88, tyre_rr=88,
            tyre_wear_fl=98, tyre_wear_fr=98, tyre_wear_rl=97, tyre_wear_rr=97,
        )
        for k, v in cambios.items():
            setattr(t, k, v)
        return t

    def poner(self, t):
        e = self.eng
        with e._lock:
            e._current = t

    def rivales(self, t, delante, detras):
        e, cars = self.eng, []
        nombres = {}
        for r, pos, frente in ((delante, t.position - 1, True), (detras, t.position + 1, False)):
            if r:
                idx = {"Torres": 1, "Perez": 2, "Lopez": 3}[r[0]]
                cars.append(coche(idx, pos, r[0], r[1], frente, t.spline))
                nombres[pos] = {"name": r[0], "first_name": r[0]}
        t.cars_data = cars
        with e._drivers_lock:
            e._drivers.clear()
            e._drivers.update(nombres)

    def cruzar_meta(self, vuelta, tiempo_ms, pos, t, combustible_usado=CONSUMO):
        """Lo mismo que hace el hilo de telemetría al completar una vuelta."""
        e = self.eng
        with e._lock:
            e._lap_history.append(e.LapRecord(lap=vuelta, time_ms=tiempo_ms,
                                              fuel_used=combustible_usado, pos=pos))
        with e._gap_snaps_lock:
            for c in t.cars_data:
                e._gap_snapshots[c["idx"]].append(e._gap_seconds(t, c))

    def proyeccion(self, mejor_ms, delta_s):
        e = self.eng
        ref = mejor_ms / 1000 / e._N_ZONES
        with e._zone_lock:
            e._zone_best[:] = [ref] * e._N_ZONES
            e._zone_cur_lap[:] = [ref + delta_s / 12] * 12 + [None] * (e._N_ZONES - 12)
        e._project_lap_time()

    def preguntar(self, frase):
        self.dicho.append((self.vuelta, f"[Piloto] {frase.removeprefix('Victor, ')}"))
        self.eng._transcribe = lambda _wav: frase
        self.eng._handle_voice("/nonexistent/pregunta.wav")

    def correr(self):
        e, reloj = self.eng, self.reloj
        e._reloj_visto = True     # por tiempo: lo anota el paquete lento, aquí no hay
        salida = self.base(speed=0.0, lap=0)
        self.rivales(salida, *VUELTAS[0][2:])
        self.poner(salida)
        e._session_briefing(salida)
        mejor, fuel, danos = 0, 26.0, (0, 0, 0, 0, 0)
        splits_ref = [46000, 59000, 48500]
        inicio = reloj.t
        for n, (tiempo, pos, delante, detras) in enumerate(VUELTAS, start=1):
            self.vuelta = n
            fl, fr, rl, rr = GOMAS[n - 1]
            anterior = VUELTAS[n - 2][1] if n > 1 else 2
            preguntado = proyectado = False
            for tic in range(0, 150, 6):
                reloj.t = inicio + (n - 1) * 155 + tic
                if n == 1 and tic >= 30:
                    danos = DANO_V1
                extra = {}
                if n > 1:
                    prev = VUELTAS[n - 2][0]
                    extra = {"last_lap_ms": prev, "best_lap_ms": mejor}
                t = self.base(
                    lap=n - 1, position=anterior if tic < 72 else pos, spline=tic / 155,
                    fuel=(litros := max(fuel - CONSUMO * tic / 155, 0.2)),
                    fuel_laps=litros / CONSUMO,
                    time_left=max(0.0, (10.5 - n) * 154_800.0 - tic * 1000),
                    tyre_fl=fl, tyre_fr=fr, tyre_rl=rl, tyre_rr=rr,
                    dmg_front=danos[0], dmg_rear=danos[1], dmg_left=danos[2], dmg_right=danos[3],
                    **extra,
                )
                self.rivales(t, delante, detras)
                self.poner(t)
                e._check_proactive_alerts()
                if tic == 18 and n in SALIDAS:
                    t.tyres_out = 3
                    e._check_fast_alerts(t, "SHM")
                    t.tyres_out = 0
                    e._check_fast_alerts(t, "SHM")
                    reloj.t += 5
                    e._check_fast_alerts(t, "SHM")
                if tic == 42 and n in BLOQUEOS:
                    t.brake, t.slip_fl = 0.9, 3.0
                    e._check_fast_alerts(t, "SHM")
                    t.brake, t.slip_fl = 0.0, 0.0
                if tic >= 78 and not proyectado and n > 1:
                    proyectado = True
                    self.proyeccion(mejor, (tiempo - mejor) / 1000)
                if tic >= 102 and not preguntado and n in PREGUNTAS:
                    preguntado = True
                    self.preguntar(PREGUNTAS[n])

            reloj.t = inicio + n * 155
            fuel = max(fuel - CONSUMO, 0.2)
            mejor_nuevo = tiempo if not mejor else min(mejor, tiempo)
            exceso = tiempo - 153400
            splits = [splits_ref[0] + exceso // 5, splits_ref[1] + exceso * 3 // 5,
                      splits_ref[2] + exceso // 5]
            t = self.base(
                lap=n, position=pos, spline=0.0, fuel=fuel, fuel_laps=fuel / CONSUMO,
                time_left=max(0.0, (9.5 - n) * 154_800.0), last_lap_ms=tiempo,
                best_lap_ms=mejor_nuevo, last_splits=splits, best_splits=splits_ref,
                tyre_fl=fl, tyre_fr=fr, tyre_rl=rl, tyre_rr=rr,
                dmg_front=danos[0], dmg_rear=danos[1], dmg_left=danos[2], dmg_right=danos[3],
            )
            self.rivales(t, delante, detras)
            self.poner(t)
            with e._zone_lock:
                e._last_zone_deltas[:] = [(0.35, 8)] if n >= 3 and exceso > 500 else []
            self.cruzar_meta(n, tiempo, pos, t, CONSUMO)
            e._announce_lap(n, tiempo, CONSUMO, pos)
            mejor = mejor_nuevo

        with e._lock:
            vueltas = list(e._lap_history)
            fin = e._current
        e._post_race_debrief(fin, vueltas)
        return self.dicho


# ─── Situaciones reales del log ──────────────────────────────────────────────
def situaciones(c: Carrera) -> list[dict]:
    e = c.eng

    def limpio(**cambios):
        e._reset_radio()
        e._alert_times.clear()
        e._lap_history.clear()
        e._prev_position = -1
        e._prev_dmg_max, e._prev_dmg_parts = 0.0, (0.0,) * 5
        e._was_off_track, e._prev_best_lap_ms = False, 0.0
        e._muted, e._gap_mode, e._nivel_radio = False, False, "normal"
        with e._zone_lock:
            e._last_zone_deltas.clear()
        c.reloj.t += 3600
        t = c.base(**cambios)
        c.rivales(t, None, None)
        c.poner(t)
        c.dicho.clear()
        return t

    def correr(origen, preparar):
        t = limpio()
        preparar(t)
        dicho = " / ".join(x for _, x in c.dicho)
        filas.append({"antes": origen, "despues": dicho})

    def alertas(t, **cambios):
        for k, v in cambios.items():
            setattr(t, k, v)
        c.poner(t)
        e._check_proactive_alerts()

    def vuelta(t, n, ms, pos, delante=None, detras=None, previas=(), zona=None):
        t.lap, t.position, t.last_lap_ms = n, pos, ms
        t.best_lap_ms = min([ms] + [p for p, _, _ in previas])
        e._pos_dicha = previas[-1][1] if previas else 0
        for i, (p_ms, p_pos, p_gap) in enumerate(previas, start=n - len(previas)):
            c.rivales(t, None, ("Torres", p_gap) if p_gap else None)
            c.cruzar_meta(i, p_ms, p_pos, t)
            e._prev_best_lap_ms = p_ms if not e._prev_best_lap_ms else min(p_ms, e._prev_best_lap_ms)
        c.rivales(t, delante, detras)
        c.cruzar_meta(n, ms, pos, t)
        c.poner(t)
        if zona:
            with e._zone_lock:
                e._last_zone_deltas[:] = [zona]
        e._announce_lap(n, ms, CONSUMO, pos)

    def salida(t):
        t.lap, t.tyres_out = 2, 3
        c.poner(t)
        e._check_fast_alerts(t, "SHM")

    def proyectada(mejor, delta):
        def f(t):
            t.lap, t.best_lap_ms = 3, mejor
            c.poner(t)
            c.proyeccion(mejor, delta)
        return f

    def briefing(t):
        t.speed, t.lap, t.fuel, t.fuel_laps = 0.0, 0, 26.0, 26.0 / CONSUMO
        c.poner(t)
        e._session_briefing(t)

    def pouhon(t):
        zona = next((i for i in range(e._N_ZONES)
                     if "pouhon" in e._zone_label_for(PISTA, i).lower()), 8)
        vuelta(t, 3, 155200, 1, previas=[(153935, 1, None), (155000, 1, None)], zona=(0.35, zona))

    filas: list[dict] = []
    correr("¡Carrera en marcha!", lambda t: alertas(t, lap=0, speed=60.0))
    correr("Gomas frías — 57°C. Dale dos vueltas antes de atacar los límites.",
           lambda t: alertas(t, lap=1, tyre_fl=57, tyre_fr=58, tyre_rl=60, tyre_rr=61))
    correr("¡Coño! Daño de golpe — morro 26%, difusor 29%, izquierda 30%, derecha 11%. "
           "¿Cómo responde el coche, Julián?",
           lambda t: alertas(t, lap=0, dmg_front=26, dmg_rear=29, dmg_left=30, dmg_right=11))
    correr("Vuelta 1, 153.935 s, segundo puesto, a 0.5 s del líder. Mantén ritmo constante, "
           "frena progresivo y temprano, y protege los neumáticos para la siguiente vuelta. "
           "¡Así se hace, Julián, récord personal y estamos a un paso del podio!",
           lambda t: vuelta(t, 1, 153935, 2, delante=("Torres", 0.5)))
    correr("¡Fuera de pista, Julián! Cuidado al reincorporarte.", salida)
    correr("Vuelta proyectada 155.146s, +1.21s vs tu mejor. Hay margen aquí.",
           proyectada(153935, 1.21))
    correr("Vuelta 2, 156.243 s, liderando. Conserva el ritmo, frena progresivo y temprano y "
           "mantén la presión de los neumáticos para la próxima vuelta.",
           lambda t: vuelta(t, 2, 156243, 1, previas=[(153935, 2, None)]))
    correr("Bajaste 2.3s esta vuelta respecto a la anterior. Rival cerrando — revisa el ritmo.",
           lambda t: vuelta(t, 3, 156400, 1, detras=("Torres", 0.8),
                            previas=[(153935, 1, 2.6), (156243, 1, 1.7)]))
    correr("En Pouhon, frena progresivo y temprano, mantén el ángulo del stick constante y "
           "acelera suavemente al salir para evitar perder tracción.", pouhon)
    correr("Vuelta proyectada 153.610s — vas camino de récord personal.",
           proyectada(153935, -0.33))
    correr("Briefing de pre-carrera. Ajusta el alerón trasero a posición media‑alta (≈70 % del "
           "rango) y pon 28 psi delante y 29 psi atrás para mantener el rango óptimo de 75‑95 °C. "
           "Con 26 L a 2,7 L/vuelta tienes suficiente combustible y los Hard son el compuesto "
           "correcto para la pista seca.", briefing)
    return filas


def hijo(args) -> None:
    reloj = Reloj()
    with tempfile.TemporaryDirectory() as d:
        eng = cargar(Path(args.src), Path(d), reloj)
        llm = Llm(eng._brain, Path(args.cache), args.lado, args.llm)
        eng._brain.complete = llm
        voz = Voz(eng, Path(args.voz) if args.voz else None)
        carrera = Carrera(eng, reloj)
        dicho = carrera.correr()
        salida = {
            "medida": voz.medida,
            "llamadas_llm": llm.n,
            "mensajes": [{"vuelta": v, "texto": x, "piloto": x.startswith("[Piloto]"),
                          "segundos": 0.0 if x.startswith("[Piloto]") else voz.segundos(x)}
                         for v, x in dicho],
        }
        if args.lado == "despues":
            eng._brain.complete = lambda *a, **k: ""
            salida["situaciones"] = [
                {**f, "s_antes": voz.segundos(f["antes"]),
                 "s_despues": voz.segundos(f["despues"]) if f["despues"] else 0.0}
                for f in situaciones(carrera)]
        Path(args.json).write_text(json.dumps(salida, ensure_ascii=False))


# ─── Informe (proceso padre) ─────────────────────────────────────────────────
def palabras(texto: str) -> int:
    return sum(1 for w in texto.split() if any(ch.isalnum() for ch in w))


def metricas(datos: dict) -> dict:
    m = [x for x in datos["mensajes"] if not x["piloto"]]
    n = [palabras(x["texto"]) for x in m]
    return {
        "Mensajes": len(m),
        "Mensajes por vuelta": round(len(m) / len(VUELTAS), 1),
        "Palabras en total": sum(n),
        "Palabras por mensaje": round(sum(n) / len(n), 1) if n else 0,
        "Mensaje más largo (palabras)": max(n, default=0),
        "Segundos hablando": round(sum(x["segundos"] for x in m), 1),
        "Segundos por vuelta": round(sum(x["segundos"] for x in m) / len(VUELTAS), 1),
    }


def celda(texto: str) -> str:
    return texto.replace("|", "\\|").replace("\n", " ")


def informe(antes: dict, despues: dict, ref: str, cache: dict) -> str:
    a, d = metricas(antes), metricas(despues)
    vacias = sum(1 for k, v in cache.items() if k.startswith("antes:") and not v)
    fallidas = (f" En {vacias} llamadas la nube no respondió y la versión anterior usa su "
                "texto de respaldo, más corto: eso favorece al «antes»." if vacias else "")
    lineas = [
        "# Radio: antes y después", "",
        f"Misma carrera simulada de {len(VUELTAS)} vueltas en Spa, mismos eventos y preguntas. "
        f"Antes: `{ref}`. Segundos: {despues['medida']}. Sin spotter (no cambió).",
        "Las respuestas del LLM de la versión anterior son reales: tres salen del log de la "
        "carrera y el resto están en `llm.json` (el nombre del piloto se sustituyó antes de "
        "enviar nada)." + fallidas,
        "", "## Medidas", "", "| Medida | Antes | Después |", "|---|---:|---:|",
        *[f"| {k} | {a[k]} | {d[k]} |" for k in a],
        "", "## Transcripción lado a lado", "", "| Vuelta | Antes | Después |", "|---|---|---|",
    ]
    for v in range(len(VUELTAS) + 1):
        ia = [x["texto"] for x in antes["mensajes"] if x["vuelta"] == v]
        de = [x["texto"] for x in despues["mensajes"] if x["vuelta"] == v]
        junta = lambda xs: "<br>".join(celda(x) for x in xs) or "(silencio)"
        lineas.append(f"| {v or 'Salida'} | {junta(ia)} | {junta(de)} |")
    lineas += [
        "", f"## Situaciones reales del log `{LOG}`", "",
        "El «antes» es el texto literal del log. El «después» es lo que dice el código nuevo "
        "ante la misma situación (sin LLM).", "",
        "| # | Antes (log) | Palabras | s | Después | Palabras | s |",
        "|---|---|---:|---:|---|---:|---:|",
    ]
    for i, f in enumerate(despues["situaciones"], start=1):
        lineas.append(
            f"| {i} | {celda(f['antes'])} | {palabras(f['antes'])} | {f['s_antes']:.1f} | "
            f"{celda(f['despues']) or '(silencio)'} | {palabras(f['despues'])} | "
            f"{f['s_despues']:.1f} |")
    return "\n".join(lineas) + "\n"


def voz_por_defecto() -> str:
    rel = Path("voices/es_davefx_medium/model.onnx")
    out = subprocess.run(["git", "-C", str(RAIZ), "worktree", "list", "--porcelain"],
                         capture_output=True, text=True).stdout
    for linea in [f"worktree {RAIZ}"] + out.splitlines():
        if linea.startswith("worktree ") and (Path(linea[9:]) / rel).exists():
            return str(Path(linea[9:]) / rel)
    return ""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ref", default="main", help="versión anterior (git)")
    p.add_argument("--llm", action="store_true", help="permite llamar al LLM por lo que falte")
    p.add_argument("--voz", default=None, help="model.onnx de Piper")
    p.add_argument("--out", default=None)
    p.add_argument("--lado", choices=("antes", "despues"), help=argparse.SUPPRESS)
    p.add_argument("--src", help=argparse.SUPPRESS)
    p.add_argument("--cache", help=argparse.SUPPRESS)
    p.add_argument("--json", help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.lado:
        return hijo(args)

    out = Path(args.out or RAIZ / "bench/results" / f"radio-{datetime.date.today()}")
    out.mkdir(parents=True, exist_ok=True)
    voz = args.voz if args.voz is not None else voz_por_defecto()
    ref = subprocess.run(["git", "-C", str(RAIZ), "rev-parse", "--short", args.ref],
                         capture_output=True, text=True, check=True).stdout.strip()
    with tempfile.TemporaryDirectory() as tmp:
        tar = subprocess.run(["git", "-C", str(RAIZ), "archive", ref, "src/victor"],
                             capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", tmp], input=tar, check=True)
        datos = {}
        for lado, src in (("antes", Path(tmp) / "src/victor"), ("despues", RAIZ / "src/victor")):
            salida = Path(tmp) / f"{lado}.json"
            cmd = [sys.executable, str(AQUI), "--lado", lado, "--src", str(src),
                   "--cache", str(out / "llm.json"), "--json", str(salida), "--voz", voz]
            r = subprocess.run(cmd + (["--llm"] if args.llm else []),
                               capture_output=True, text=True,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            if r.returncode:
                sys.exit(f"Falló el lado '{lado}':\n{r.stderr[-3000:]}")
            datos[lado] = json.loads(salida.read_text())
    cache = json.loads((out / "llm.json").read_text()) if (out / "llm.json").exists() else {}
    (out / "informe.md").write_text(informe(datos["antes"], datos["despues"], ref, cache))
    for k, v in metricas(datos["antes"]).items():
        print(f"{k:32} {v:>8} -> {metricas(datos['despues'])[k]}")
    print(f"LLM usados: antes {datos['antes']['llamadas_llm']}, "
          f"después {datos['despues']['llamadas_llm']}. Informe: {out / 'informe.md'}")


if __name__ == "__main__":
    main()
