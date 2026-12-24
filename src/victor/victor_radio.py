"""Victor — radio: qué se dice, cuándo y con cuántas palabras.

Funciones puras (sin telemetría, sin audio, sin red). Cada mensaje responde
«¿qué hago ahora?» o «¿qué cambió?»; si no cambia una decisión, no se dice.
Orden primero, dato después y solo si ayuda, una idea por mensaje.

Los números salen de aquí ya dichos en palabras, como en una radio de equipo:
así el presupuesto de palabras es el real y Piper no tiene que adivinar.
"""
from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass, field, replace
from typing import Callable, Optional

# ─── Presupuestos, importancia y niveles ─────────────────────────────────────

PRESUPUESTO = {"critico": 6, "aviso": 9, "vuelta": 10, "respuesta": 14, "resumen": 25}

CRITICO, IMPORTANTE, NORMAL, DETALLE = 0, 1, 2, 3      # importancia de un aviso
LIBRE, MEDIO, MINIMO = "libre", "medio", "minimo"      # charla según la pista
NIVELES = ("importante", "normal", "entrenador")       # charla según el piloto

_TOPE_SITUACION = {MINIMO: IMPORTANTE, MEDIO: NORMAL, LIBRE: DETALLE}
_TOPE_NIVEL = {"importante": IMPORTANTE, "normal": DETALLE, "entrenador": DETALLE}

# Umbrales (s)
_RIVAL_ENCIMA_S = 1.0
_TRAFICO_AMBOS_S = 1.5
_RIVAL_CERCA_S = 2.5

# Combustible (vueltas de autonomía)
COMB_CRITICO = 1.8
COMB_BAJO = 3.5
_AHORRO_MAX = 0.10          # por encima de esto no se salva ahorrando: hay parada

# Daños (escala AC 0-100)
DANO_AVISO = 30.0           # a partir de aquí se avisa
DANO_BOX = 60.0             # en cualquier pieza: a boxes
DANO_CENTRO_BOX = 50.0      # centro (chasis/motor): a boxes

DESGASTE_AVISO = 25.0       # % de goma restante

# Segundos hasta poder repetir un aviso que no empeoró
_REARME = {"fuel": 600, "fuel_critico": 150, "fuel_plan": 900, "gomas": 300,
           "gomas_limite": 300, "frias": 900, "desgaste": 600, "dano": 600, "bloqueo": 90}
_REARME_VUELTA = {"sector": 450, "ritmo": 450, "rival": 150}   # récord, posición y tiempo no


@dataclass(eq=False)
class Marca:
    """Algo anotado como dicho. Si al final no suena, se olvida esa marca."""
    clave: str
    nivel: int                      # 0 = «ya se normalizó»
    cuando: float


@dataclass(frozen=True)
class Aviso:
    importancia: int
    texto: str
    clave: str = ""
    nivel: int = 1                  # gravedad: si sube, se puede repetir
    marca: Optional[Marca] = field(default=None, compare=False)


@dataclass(frozen=True)
class Rival:
    nombre: str
    gap: float                      # segundos
    cambio: Optional[float]         # variación del gap (negativo = se cierra)
    delante: bool


def _si(_importancia: int) -> bool:
    return True


# ─── Números como en la radio ────────────────────────────────────────────────

_HASTA_29 = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce "
             "quince dieciséis diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés "
             "veinticuatro veinticinco veintiséis veintisiete veintiocho veintinueve").split()
_DECENAS = {3: "treinta", 4: "cuarenta", 5: "cincuenta", 6: "sesenta", 7: "setenta",
            8: "ochenta", 9: "noventa"}
_CENTENAS = {1: "ciento", 2: "doscientos", 3: "trescientos", 4: "cuatrocientos",
             5: "quinientos", 6: "seiscientos", 7: "setecientos", 8: "ochocientos",
             9: "novecientos"}
_ORDINALES = ("", "primero", "segundo", "tercero", "cuarto", "quinto", "sexto", "séptimo",
              "octavo", "noveno", "décimo")


def numero(n: int) -> str:
    n = int(n)
    if n < 0 or n >= 1000:
        return str(n)
    if n < 30:
        return _HASTA_29[n]
    if n < 100:
        d, u = divmod(n, 10)
        return _DECENAS[d] + (f" y {_HASTA_29[u]}" if u else "")
    if n == 100:
        return "cien"
    c, resto = divmod(n, 100)
    return _CENTENAS[c] + (f" {numero(resto)}" if resto else "")


def ordinal(n: int) -> str:
    return _ORDINALES[n] if 0 < n < len(_ORDINALES) else f"puesto {numero(n)}"


def dicho_puesto(pos: int) -> dict[str, str]:
    """El puesto según cómo se use: «segundo», «a segundo», y a partir del
    undécimo «al puesto once» / «en el puesto once»."""
    o = ordinal(pos)
    alto = o.startswith("puesto ")
    return {"n": o, "a": f"al {o}" if alto else f"a {o}", "en": f"en el {o}" if alto else o}


def _por_ciento(n: int) -> str:
    return "uno por ciento" if n == 1 else f"un {numero(n)} por ciento"


def _may(s: str) -> str:
    """Mayúscula inicial, también tras «¡»."""
    for i, c in enumerate(s):
        if c.isalpha():
            return s[:i] + c.upper() + s[i + 1:]
    return s


def _cuantos(n: int, singular: str, plural: str, femenino: bool) -> str:
    """«una vuelta», «un segundo», «veintiún segundos», «dos décimas»."""
    w = numero(n)
    if w.endswith("uno"):
        w = w[:-3] + ("una" if femenino else "ún" if w.endswith("veintiuno") else "un")
    return f"{w} {singular if n == 1 else plural}"


def tiempo(ms: float) -> str:
    """Tiempo de vuelta sin el minuto y con una décima: «cuarenta y dos seis».
    En el minuto justo no quedan segundos que decir: ahí sí se dice el minuto."""
    decimas = int(round(ms / 100.0))
    minutos, resto = divmod(decimas, 600)
    seg, d = divmod(resto, 10)
    if minutos and not seg:
        justo = _cuantos(minutos, "minuto", "minutos", False)
        if not d:
            return f"{justo} clavado{'s' if minutos > 1 else ''}"
        return f"{justo} y {_cuantos(d, 'décima', 'décimas', True)}"
    cabeza = f"cero {numero(seg)}" if minutos and seg < 10 else numero(seg)
    return f"{cabeza} {numero(d)}"


def diferencia(segundos: float) -> str:
    """Gap o pérdida: en décimas por debajo del segundo, si no con un decimal."""
    s = abs(segundos)
    if s < 0.95:
        return _cuantos(max(1, int(round(s * 10))), "décima", "décimas", True)
    entero, decimal = divmod(int(round(s * 10)), 10)
    if not decimal or s >= 10:
        return _cuantos(int(round(s)), "segundo", "segundos", False)
    return f"{numero(entero)} coma {numero(decimal)}"


def vueltas(v: float) -> str:
    """Autonomía siempre hacia abajo: 2,9 vueltas son «dos vueltas»."""
    n = int(v + 1e-6)
    return "menos de una vuelta" if n < 1 else _cuantos(n, "vuelta", "vueltas", True)


def _decimal(x: float) -> str:
    entero, d = divmod(int(round(x * 10)), 10)
    return f"{numero(entero)} coma {numero(d)}" if d else numero(entero)


# ─── Presupuesto de palabras y recorte del LLM ───────────────────────────────

def palabras(texto: str) -> int:
    return sum(1 for w in (texto or "").split() if any(c.isalnum() for c in w))


_FRASE = re.compile(r"(?<=[.!?…])\s+")


def recortar(texto: str, tipo: str) -> Optional[str]:
    """Respuesta del LLM dentro del presupuesto. Si se pasa, la primera frase
    completa; si ni esa cabe, None (usar la versión determinista). Nunca corta
    a mitad de frase."""
    limpio = " ".join(re.sub(r"[*_`#]+", "", texto or "").split())
    if not palabras(limpio):
        return None
    tope = PRESUPUESTO[tipo]
    if palabras(limpio) <= tope:
        return limpio
    primera = _FRASE.split(limpio)[0]
    if primera[-1] in ".!?…" and palabras(primera) <= tope:
        return primera
    return None


_VALOR = {numero(i): i for i in range(101)}


def _cifras(texto: str) -> set[float]:
    """Números que aparecen en un texto, escritos con dígitos o en palabras."""
    t = (texto or "").lower()
    out = {float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", t)}
    w = re.findall(r"[a-záéíóúñ]+", t)
    valores: list[tuple[int, float]] = []       # (posición, valor)
    i = 0
    while i < len(w):
        v = _VALOR.get(w[i])
        if v is None:
            i += 1
            continue
        ini = i
        if v % 10 == 0 and 30 <= v < 100 and w[i + 1:i + 2] == ["y"] and 0 < _VALOR.get(
                w[i + 2] if i + 2 < len(w) else "", 0) < 10:
            v += _VALOR[w[i + 2]]
            i += 2
        i += 1
        if w[i:i + 1] == ["coma"] and i + 1 < len(w) and w[i + 1] in _VALOR:
            v += _VALOR[w[i + 1]] / 10
            i += 2
        valores.append((ini, float(v)))
    return out | {v for _, v in valores}


def cifras_inventadas(respuesta: str, contexto: str) -> set[float]:
    """Cifras de la respuesta que no salen de los datos. El 1 no cuenta
    («una cosa», «un momento»)."""
    return _cifras(respuesta) - _cifras(contexto) - {1.0}


# ─── Nivel de charla ─────────────────────────────────────────────────────────

def situacion(*, rival_delante: Optional[float] = None, rival_detras: Optional[float] = None,
              trafico_delante: Optional[float] = None, trafico_detras: Optional[float] = None,
              primera_vuelta: bool = False, final: bool = False) -> str:
    """Cuánto cabe ahora en la cabeza del piloto. Gaps en segundos."""
    rivales = [g for g in (rival_delante, rival_detras) if g is not None]
    emparedado = (trafico_delante is not None and trafico_detras is not None
                  and max(trafico_delante, trafico_detras) < _TRAFICO_AMBOS_S)
    if emparedado or any(g < _RIVAL_ENCIMA_S for g in rivales):
        return MINIMO
    if primera_vuelta or final or any(g < _RIVAL_CERCA_S for g in rivales):
        return MEDIO
    return LIBRE


def permitido(importancia: int, sit: str, nivel: str) -> bool:
    if importancia == CRITICO:
        return True
    return importancia <= min(_TOPE_SITUACION[sit], _TOPE_NIVEL[nivel])


# ─── Frases y memoria ────────────────────────────────────────────────────────

FRASES: dict[str, tuple[str, ...]] = {
    "combustible_critico": ("Box, box. Combustible.", "Entra ahora. Casi sin combustible.",
                            "A boxes ya. Combustible."),
    "combustible_bajo": ("Combustible para {n}. Piensa en la parada.",
                         "Tienes {n} de combustible. Planea boxes."),
    "combustible_justo": ("Combustible justo. Cuida el acelerador.",
                          "Llegas justo. Levanta antes."),
    "combustible_ahorra": ("Ahorra {n} y llegas.", "Para llegar, ahorra {n}."),
    "combustible_no_llega": ("No llegas por {n}. Parada.", "Corto por {n}. Hay parada."),
    "combustible_ok": ("Combustible bien otra vez.", "Combustible bien, ya está."),
    "gomas_limite": ("{sujeto} al límite. Afloja.", "{sujeto} al límite. Baja."),
    "gomas_calientes_atras": ("{sujeto}. Suave a la salida.", "{sujeto}. Acelera progresivo."),
    "gomas_calientes": ("{sujeto}. Entra más suave.", "{sujeto}. Cuida las curvas lentas."),
    "gomas_frias": ("{sujeto}, dos vueltas con calma.", "{sujeto}. Sube el ritmo poco a poco."),
    "gomas_ok": ("Gomas bien otra vez.", "Temperatura de gomas bien."),
    "desgaste": ("Gomas muy gastadas. Piensa en la parada.", "Quedan pocas gomas. Planea boxes."),
    "dano_box_choque": ("¡Hostia! Daño fuerte. A boxes.", "Daño grave, Julián. Box, box.",
                        "¡Uf! Daño fuerte. A boxes."),
    "dano_box": ("Daño fuerte. A boxes.", "El coche está mal. Box."),
    "dano_seguir_choque": ("Golpe {zona}. Puedes seguir.", "¡Uf! Golpe {zona}. Puedes seguir."),
    "dano_seguir": ("Daño {zona}. Puedes seguir.", "Sigue con cuidado, daño {zona}."),
    "dano_leve": ("Toque {zona}. Sigue.", "Toque {zona}, sin importancia."),
    "dano_reparado": ("Coche reparado.", "Daño reparado."),
    "bloqueo": ("Bloqueas {rueda}.", "Bloqueo {rueda}. Frena progresivo."),
    "fuera_pista": ("Cuidado al volver.", "Vuelve con calma."),
    "puestos": ("Ahora {n}.", "Bajas {a}."),
    "proy_mejor": ("Vas {n} mejor que tu mejor.", "Ganas {n} contra tu mejor."),
    "proy_peor": ("Vas {n} detrás de tu mejor.", "Pierdes {n} contra tu mejor."),
}
CLAVES_CRITICAS = {"combustible_critico", "gomas_limite", "dano_box_choque", "dano_box"}


class Memoria:
    """Lo ya dicho (o en espera de sonar). Un aviso vuelve solo si empeoró de
    nivel o pasó mucho. La tocan varios hilos."""

    def __init__(self) -> None:
        self._dicho: dict[str, list[Marca]] = {}
        self._variante: dict[str, int] = {}
        self._lock = threading.Lock()

    def _anotar(self, marcas: list[Marca], marca: Marca) -> Marca:
        marcas.append(marca)
        del marcas[:-4]             # solo hace falta poder deshacer lo reciente
        return marca

    def decir(self, clave: str, nivel: int, ahora: float, rearme: float) -> Optional[Marca]:
        with self._lock:
            marcas = self._dicho.setdefault(clave, [])
            if marcas and nivel <= marcas[-1].nivel and ahora - marcas[-1].cuando < rearme:
                return None
            return self._anotar(marcas, Marca(clave, nivel, ahora))

    def resuelto(self, clave: str, critico: int = 2) -> Optional[Marca]:
        """Una sola vez si lo que se avisó como crítico ya se normalizó."""
        with self._lock:
            marcas = self._dicho.get(clave)
            if not marcas or marcas[-1].nivel < critico:
                return None
            return self._anotar(marcas, Marca(clave, 0, 0.0))

    def olvidar(self, marca: Marca) -> None:
        """Lo anotado no llegó a sonar: queda lo que hubiera antes."""
        with self._lock:
            marcas = self._dicho.get(marca.clave, [])
            if marca in marcas:
                marcas.remove(marca)

    def caducar(self, clave: str, critico: int) -> None:
        """Ya no pasa nada: lo que se avisó como menor se olvida sin anunciarlo."""
        with self._lock:
            marcas = self._dicho.get(clave)
            if marcas and 0 < marcas[-1].nivel < critico:
                del self._dicho[clave]

    def reset(self) -> None:
        with self._lock:
            self._dicho.clear()

    def frase(self, clave: str, **datos: str) -> str:
        """Siguiente variante de `clave`: nunca la misma dos veces seguidas."""
        variantes = FRASES[clave]
        i = (self._variante.get(clave, -1) + 1) % len(variantes)
        self._variante[clave] = i
        return _may(variantes[i].format(**datos))


def _emitir(m: Memoria, pasa: Callable[[int], bool], importancia: int, clave: str, nivel: int,
            ahora: float, rearme: str, frase: str, **datos: str) -> Optional[Aviso]:
    """Lo que el nivel de charla calla NO queda anotado: se descarta y ya."""
    marca = pasa(importancia) and m.decir(clave, nivel, ahora, _REARME[rearme])
    if not marca:
        return None
    return Aviso(importancia, m.frase(frase, **datos), clave, marca=marca)


def _normalizado(m: Memoria, pasa: Callable[[int], bool], clave: str, frase: str,
                 critico: int = 2) -> Optional[Aviso]:
    marca = pasa(IMPORTANTE) and m.resuelto(clave, critico)
    if not marca:
        return None
    return Aviso(IMPORTANTE, m.frase(frase), clave, marca=marca)


# ─── Combustible ─────────────────────────────────────────────────────────────

def vueltas_restantes(sesion: int, time_left_ms: float, ref_vuelta_ms: float,
                      avance: float = 0.0,
                      por_tiempo: Optional[bool] = None,
                      lider: Optional[float] = None,
                      lider_en_meta: bool = False,
                      primero: bool = True) -> Optional[float]:
    """Vueltas que faltan hasta meta en una carrera por tiempo; con el reloj a
    cero o en negativo, lo que quede de esta. None si no se puede saber (carrera
    por vueltas: AC no manda el total y no se inventa). `por_tiempo` dice si se
    ha visto correr el reloj; sin saberlo, el -1 del lector significa «por
    vueltas».

    La bandera cae cuando cruza el LÍDER con el reloj agotado. Sin ir primero,
    `lider` es su posición en la pista (0-1) y `lider_en_meta` dice que ya la
    tomó. Sin datos suyos se cuenta solo hasta su propio cruce: suponer otra
    vuelta devolvería el «box» falso del final."""
    if sesion != 2 or ref_vuelta_ms < 30_000 or not time_left_ms < 100_000_000:
        return None
    if time_left_ms <= 0 and (por_tiempo is False or (por_tiempo is None and time_left_ms == -1)):
        return None
    # `avance`: fracción ya recorrida de esta vuelta (spline). La bandera cae al
    # cruzar meta después de agotarse el reloj.
    reloj = max(0.0, time_left_ms) / ref_vuelta_ms     # en vueltas
    total = int(avance + reloj) + 1
    if not primero and reloj < 1.0:
        if lider_en_meta:
            total = 1
        elif lider is not None:
            hasta_meta = 1.0 - lider
            bandera = hasta_meta + max(0, math.ceil(reloj - hasta_meta))
            total = max(0, math.ceil(bandera - (1.0 - avance))) + 1
    return total - avance if avance else total


def estado_combustible(tengo: float, faltan: Optional[int]) -> str:
    if tengo <= 0:
        return "sin_dato"
    if not faltan:
        return "autonomia"
    if tengo - faltan >= 1.0:
        return "llega"
    if tengo >= faltan:
        return "justo"
    return "ahorra" if (faltan - tengo) / faltan <= _AHORRO_MAX else "falta"


def _pct_ahorro(tengo: float, faltan: int) -> int:
    return max(1, math.ceil((faltan - tengo) / faltan * 100))


def aviso_combustible(m: Memoria, tengo: float, faltan: Optional[int], ahora: float,
                      pasa: Callable[[int], bool] = _si) -> Optional[Aviso]:
    estado = estado_combustible(tengo, faltan)
    if estado in ("sin_dato", "llega"):
        return _normalizado(m, pasa, "fuel", "combustible_ok") if estado == "llega" else None
    if tengo <= COMB_CRITICO and estado != "justo":
        return _emitir(m, pasa, CRITICO, "fuel", 2, ahora, "fuel_critico", "combustible_critico")
    pct = _por_ciento(_pct_ahorro(tengo, faltan)) if estado == "ahorra" else ""
    if tengo <= COMB_BAJO:
        frase, datos = {"ahorra": ("combustible_ahorra", {"n": pct}),
                        "justo": ("combustible_justo", {})}.get(
            estado, ("combustible_bajo", {"n": vueltas(tengo)}))
        return _emitir(m, pasa, IMPORTANTE, "fuel", 1, ahora, "fuel", frase, **datos)
    if estado == "ahorra":
        return _emitir(m, pasa, IMPORTANTE, "fuel_plan", 1, ahora, "fuel_plan",
                       "combustible_ahorra", n=pct)
    if estado == "falta":
        return _emitir(m, pasa, NORMAL, "fuel_plan", 1, ahora, "fuel_plan",
                       "combustible_no_llega", n=vueltas(faltan - tengo))
    return _normalizado(m, pasa, "fuel", "combustible_ok")


# ─── Gomas ───────────────────────────────────────────────────────────────────

RUEDAS = ("delante izquierda", "delante derecha", "detrás izquierda", "detrás derecha")
_RUEDA_GOMA = ("Delantera izquierda", "Delantera derecha", "Trasera izquierda", "Trasera derecha")
_GRUPOS = {frozenset((0, 1, 2, 3)): "Gomas", frozenset((0, 1)): "Delanteras",
           frozenset((2, 3)): "Traseras", frozenset((0, 2)): "Izquierdas",
           frozenset((1, 3)): "Derechas"}


def _estado_rueda(temp: float, lo: float, hi: float) -> str:
    if temp > hi + 10:
        return "limite"
    if temp > hi:
        return "calientes"
    if temp < lo * 0.85:
        return "frias"
    return "bien"


def estado_gomas(temps, lo: float, hi: float) -> tuple[str, str]:
    """(estado, a qué ruedas afecta) agrupando por eje o por lado.
    `temps` en orden DI, DD, TI, TD."""
    if not any(t > 0 for t in temps):
        return "sin_dato", "Gomas"
    estados = [_estado_rueda(t, lo, hi) if t > 0 else "bien" for t in temps]
    for peor, incluye in (("limite", ("limite",)), ("calientes", ("limite", "calientes")),
                          ("frias", ("frias",))):
        if peor in estados:
            ruedas = frozenset(i for i, e in enumerate(estados) if e in incluye)
            if len(ruedas) == 1:
                return peor, _RUEDA_GOMA[next(iter(ruedas))]
            return peor, _GRUPOS.get(ruedas, "Gomas")
    return "bien", "Gomas"


def _con_estado(estado: str, sujeto: str) -> str:
    """«Traseras calientes», «Trasera izquierda fría», «Gomas al límite»."""
    singular = " " in sujeto
    adj = {"bien": "bien", "limite": "al límite",
           "calientes": "caliente" if singular else "calientes",
           "frias": "fría" if singular else "frías"}[estado]
    return f"{sujeto} {adj}"


def aviso_gomas(m: Memoria, temps, lo: float, hi: float, ahora: float,
                pasa: Callable[[int], bool] = _si) -> Optional[Aviso]:
    estado, sujeto = estado_gomas(temps, lo, hi)
    if estado == "limite":
        return _emitir(m, pasa, CRITICO, "gomas", 2, ahora, "gomas_limite", "gomas_limite",
                       sujeto=sujeto)
    if estado == "calientes":
        frase = "gomas_calientes_atras" if "raser" in sujeto else "gomas_calientes"
        return _emitir(m, pasa, NORMAL, "gomas", 1, ahora, "gomas", frase,
                       sujeto=_con_estado(estado, sujeto))
    if estado == "frias":
        return _emitir(m, pasa, NORMAL, "frias", 1, ahora, "frias", "gomas_frias",
                       sujeto=_con_estado(estado, sujeto))
    if estado == "bien":
        return _normalizado(m, pasa, "gomas", "gomas_ok")
    return None


def aviso_desgaste(m: Memoria, vida_min: float, ahora: float,
                   pasa: Callable[[int], bool] = _si) -> Optional[Aviso]:
    if not 0 < vida_min < DESGASTE_AVISO:
        return None
    return _emitir(m, pasa, NORMAL, "desgaste", 1, ahora, "desgaste", "desgaste")


# ─── Daños y bloqueos ────────────────────────────────────────────────────────

ZONAS_DANO = ("delante", "detrás", "izquierda", "derecha", "centro")  # orden de AC


def veredicto_dano(danos) -> str:
    """'box' | 'seguir' | '' a partir de (frente, atrás, izq, der, centro)."""
    if max(danos) >= DANO_BOX or danos[4] >= DANO_CENTRO_BOX:
        return "box"
    return "seguir" if max(danos) >= DANO_AVISO else ""


_ZONA_DICHA = {"delante": "delante", "detrás": "detrás", "izquierda": "a la izquierda",
               "derecha": "a la derecha", "centro": "en el centro"}


def _zona(danos) -> str:
    """La pieza más dañada, ya dicha como va en la frase."""
    return _ZONA_DICHA[ZONAS_DANO[max(range(5), key=lambda i: danos[i])]]


_DANO_BOX_NIVEL = 3          # en la memoria: 1 leve, 2 seguir, 3 a boxes


def aviso_dano(m: Memoria, zona: str, veredicto: str, choque: bool = True,
               ahora: float = 0.0) -> Optional[Aviso]:
    """Un golpe nuevo (`choque`) se dice siempre; el daño que sigue ahí, solo
    si empeoró o pasó mucho."""
    box = veredicto == "box"
    zona = _ZONA_DICHA.get(zona, zona)
    gravedad = _DANO_BOX_NIVEL if box else 2 if veredicto == "seguir" else 1
    nuevo = m.decir("dano", gravedad, ahora, _REARME["dano"])
    if not (choque or nuevo):
        return None
    if box:
        texto = m.frase("dano_box_choque" if choque else "dano_box")
    elif veredicto == "seguir":
        texto = m.frase("dano_seguir_choque" if choque else "dano_seguir", zona=zona)
    else:
        texto = m.frase("dano_leve", zona=zona)
    return Aviso(CRITICO if box else IMPORTANTE, texto, "dano", marca=nuevo)


def dano_reparado(m: Memoria, pasa: Callable[[int], bool] = _si) -> Optional[Aviso]:
    """Se anuncia solo si se mandó a boxes."""
    aviso = _normalizado(m, pasa, "dano", "dano_reparado", _DANO_BOX_NIVEL)
    if aviso is None:
        m.caducar("dano", _DANO_BOX_NIVEL)
    return aviso


def aviso_bloqueo(m: Memoria, rueda: str, ahora: float,
                  pasa: Callable[[int], bool] = _si) -> Optional[Aviso]:
    return _emitir(m, pasa, NORMAL, "bloqueo", 1, ahora, "bloqueo", "bloqueo", rueda=rueda)


# ─── Fin de vuelta ───────────────────────────────────────────────────────────

_RECORD = ("Mejor vuelta. {t}.", "¡Récord, Julián! {t}.", "Vuelta rápida. {t}.")
_CAMBIO_RIVAL_S = 0.3
_RIVAL_RELEVANTE_S = 5.0


def _a(nombre: str) -> str:
    return f"al {nombre[3:]}" if nombre.startswith("El ") else f"a {nombre}"


def _frase_rival(r: Rival) -> str:
    nombre = r.nombre or ("El de delante" if r.delante else "El de atrás")
    d = diferencia(r.gap)
    if r.delante:
        return (f"Alcanzas {_a(nombre)}, a {d}." if r.cambio < 0
                else f"{nombre} se escapa, a {d}.")
    return f"{nombre} se {'acerca' if r.cambio < 0 else 'aleja'}, a {d}."


def _peor_sector(deltas) -> Optional[tuple[int, float]]:
    if not deltas or len(deltas) != 3:
        return None
    i = max(range(3), key=lambda k: deltas[k])
    return i, deltas[i] / 1000.0


def fin_de_vuelta(*, sesion: int, vuelta: int, tiempo_ms: float, mejor_previo_ms: float,
                  mejor_ms: float, posicion: int, posicion_dicha: int, rivales: list[Rival],
                  deltas, deltas_previos, tiempos: list[float], nivel: str,
                  cada: int, zona: Optional[tuple[str, float]] = None) -> list[Aviso]:
    """Candidatos al cruzar meta, del más útil al menos. Se dice UNO como mucho;
    lista vacía = silencio. Nunca consumo, temperaturas ni consejos genéricos."""
    if tiempo_ms < 30_000:
        return []
    out: list[Aviso] = []
    t = tiempo(tiempo_ms)
    record = mejor_previo_ms > 0 and tiempo_ms < mejor_previo_ms
    if record:
        out.append(Aviso(NORMAL, _RECORD[vuelta % len(_RECORD)].format(t=_may(t)), "record"))
    cronometrada = sesion in (1, 3, 4)
    if cronometrada and not record:
        dif = (tiempo_ms - mejor_ms) / 1000.0 if mejor_ms > 0 else 0.0
        cola = f" A {diferencia(dif)}." if 0.05 <= dif <= 10.0 else ""
        out.append(Aviso(NORMAL, _may(f"{t}.{cola}"), "tiempo"))

    if sesion == 2:
        if posicion > 0 and posicion_dicha > 0 and posicion != posicion_dicha:
            out.append(Aviso(NORMAL, f"Ahora {ordinal(posicion)}.", "posicion"))
        utiles = [r for r in rivales
                  if r.cambio is not None and abs(r.cambio) >= _CAMBIO_RIVAL_S
                  and r.gap <= _RIVAL_RELEVANTE_S]
        # Primero la amenaza (el de atrás cerrando), luego la oportunidad.
        utiles.sort(key=lambda r: (r.cambio >= 0, r.delante, r.gap))
        # Al de atrás no lo ve: si se acerca, eso no se calla ni en pelea.
        out += [Aviso(IMPORTANTE if not r.delante and r.cambio < 0 else NORMAL, _may(_frase_rival(r)),
                      f"rival-{'delante' if r.delante else 'atras'}-{r.nombre}",
                      2 if r.gap < _RIVAL_ENCIMA_S else 1) for r in utiles]

    peor = _peor_sector(deltas)
    if peor:
        i, perdida = peor
        umbral = 0.15 if nivel == "entrenador" else 0.3
        repetido = bool(deltas_previos) and len(deltas_previos) == 3 and \
            deltas_previos[i] / 1000.0 >= umbral
        # Una pérdida de varios segundos es un trompo: eso ya lo vio él.
        if umbral <= perdida <= 3.0 and (repetido or nivel == "entrenador"):
            out.append(Aviso(NORMAL, f"Pierdes {diferencia(perdida)} en el {numero(i + 1)}.",
                             f"sector-{i + 1}", 2 if perdida >= 0.6 else 1))

    if zona and nivel == "entrenador" and _zona_hablable(zona[0]) and zona[1] <= 3.0:
        out.append(Aviso(NORMAL, f"Pierdes {diferencia(zona[1])} en {_zona_hablable(zona[0])}.",
                         "sector-zona"))

    ult = [x for x in tiempos[-4:] if x > 0]
    if len(ult) == 4 and all(b > a for a, b in zip(ult, ult[1:])) and ult[-1] - ult[0] >= 600:
        out.append(Aviso(NORMAL, "Ritmo cayendo tres vueltas seguidas.", "ritmo"))

    intervalo = 1 if nivel == "entrenador" else cada
    if (not cronometrada and not record and nivel != "importante" and cada > 0
            and vuelta % intervalo == 0):
        out.append(Aviso(DETALLE, _may(f"{t}."), "tiempo"))
    return out


def elegir(m: Memoria, candidatos: list[Aviso], ahora: float,
           pasa: Callable[[int], bool] = _si) -> Optional[Aviso]:
    """Como mucho UNO: el primero que quepa ahora y que no esté ya dicho."""
    for a in candidatos:
        if not pasa(a.importancia):
            continue
        rearme = _REARME_VUELTA.get(a.clave.split("-")[0])
        if rearme is None:
            return a
        marca = m.decir(a.clave, a.nivel, ahora, rearme)
        if marca:
            return replace(a, marca=marca)
    return None


# ─── Respuestas a preguntas ──────────────────────────────────────────────────

@dataclass
class Foto:
    """Lo que Victor sabe ahora mismo, ya en unidades de decisión."""
    posicion: int = 0
    coches: int = 1
    sesion: int = 2
    delante: Optional[Rival] = None
    detras: Optional[Rival] = None
    litros: float = 0.0
    vueltas_comb: float = 0.0
    consumo: float = 0.0
    restantes: Optional[int] = None
    temps: tuple = (0, 0, 0, 0)
    rango: tuple = (75, 95)
    desgaste: float = 0.0
    danos: tuple = (0, 0, 0, 0, 0)
    deltas: Optional[list] = None


@dataclass(frozen=True)
class Respuesta:
    texto: str
    detalle: str


def _gastadas(f: Foto) -> bool:
    return 0 < f.desgaste < DESGASTE_AVISO


def _litros(f: Foto) -> str:
    return _cuantos(int(round(f.litros)), "litro", "litros", False)


def _r_combustible(f: Foto) -> Respuesta:
    estado = estado_combustible(f.vueltas_comb, f.restantes)
    if estado == "sin_dato":
        texto = "Aún no sé el consumo." if f.litros > 0 else "Sin dato de combustible."
        litros = f"Tienes {_litros(f)}. " if f.litros > 0 else ""
        return Respuesta(texto, f"{litros}Necesito una vuelta completa para calcular.")
    if estado == "autonomia":
        cola = " Entra ya." if f.vueltas_comb < 1 else ""
        texto = f"Para {vueltas(f.vueltas_comb)}.{cola}"
    elif estado == "llega":
        n = int(f.vueltas_comb - f.restantes + 1e-6)
        sobra = "Te sobra" if n == 1 else "Te sobran"
        texto = f"Sí, alcanza. {sobra} {vueltas(n)}."
    elif estado == "justo":
        texto = "Alcanza justo. Cuida el acelerador."
    elif estado == "ahorra":
        texto = f"No alcanza. Ahorra {_por_ciento(_pct_ahorro(f.vueltas_comb, f.restantes))}."
    else:
        deficit = f.restantes - f.vueltas_comb
        falta = "Te faltan" if int(deficit + 1e-6) > 1 else "Te falta"
        texto = f"No alcanza. {falta} {vueltas(deficit)}."
    gasto = f" Gastas {_decimal(f.consumo)} por vuelta." if f.consumo > 0 else ""
    queda = "Queda" if round(f.litros) == 1 else "Quedan"
    return Respuesta(texto, f"{queda} {_litros(f)}, para {vueltas(f.vueltas_comb)}.{gasto}")


def _gap(r: Rival, con_nombre: bool = True) -> str:
    lado = "Delante" if r.delante else "Detrás"
    nombre = f" {r.nombre}" if con_nombre and r.nombre and not r.nombre.startswith("El ") else ""
    return f"{lado}{nombre}, {diferencia(r.gap)}."


def _tendencia(r: Rival) -> str:
    if r.cambio is None or abs(r.cambio) < 0.1:
        return "estable"
    if r.delante:
        return "lo alcanzas" if r.cambio < 0 else "se escapa"
    return "se acerca" if r.cambio < 0 else "se aleja"


def _r_gap(f: Foto, lado: str) -> Respuesta:
    rivales = [r for r in (f.delante, f.detras) if r]
    if lado:
        rivales = [r for r in rivales if r.delante == (lado == "delante")]
    if not rivales:
        return Respuesta("No tengo datos de ese rival." if lado else "No tengo datos de rivales.",
                         "La telemetría no trae ningún coche cerca para darte el gap.")
    detalle = " ".join(f"{_gap(r)[:-1]}, {_tendencia(r)}." for r in rivales)
    return Respuesta(" ".join(_gap(r) for r in rivales), detalle)


def _r_posicion(f: Foto) -> Respuesta:
    if f.posicion <= 0:
        return Respuesta("Sin dato de posición.", "La telemetría todavía no marca tu posición.")
    texto = "Vas primero." if f.posicion == 1 else _may(f"{ordinal(f.posicion)}.")
    de = f"Vas {dicho_puesto(f.posicion)['en']} de {numero(f.coches)}."
    gaps = " ".join(_gap(r) for r in (f.delante, f.detras) if r)
    return Respuesta(texto, f"{de} {gaps}".strip())


def _frase_gomas(f: Foto) -> str:
    estado, sujeto = estado_gomas(f.temps, *f.rango)
    if estado == "sin_dato":
        return "No tengo temperaturas ahora."
    texto = f"{_con_estado(estado, sujeto)}."
    if estado != "bien":
        resto = {"Traseras": (0, 1), "Delanteras": (2, 3)}.get(sujeto)
        if resto and all(_estado_rueda(f.temps[i], *f.rango) == "bien" for i in resto):
            texto += f" {'Delanteras' if sujeto == 'Traseras' else 'Traseras'} bien."
        elif sujeto not in ("Gomas", "Traseras", "Delanteras"):
            texto += " El resto bien."
    return f"{texto} Muy gastadas." if _gastadas(f) else texto


def _r_gomas(f: Foto, pide_grados: bool) -> Respuesta:
    if not any(t > 0 for t in f.temps):
        return Respuesta("No tengo temperaturas ahora.",
                         "El juego no está enviando la temperatura de las gomas.")
    di, dd, ti, td = (numero(round(t)) for t in f.temps)
    vida = f" Vida {numero(round(f.desgaste))} por ciento." if f.desgaste > 0 else ""
    detalle = f"Delante {di} y {dd}; detrás {ti} y {td} grados.{vida}"
    if pide_grados:
        texto = (f"Delanteras {numero(round(max(f.temps[:2])))} grados, "
                 f"traseras {numero(round(max(f.temps[2:])))}.")
    else:
        texto = _frase_gomas(f)
    return Respuesta(texto, detalle)


def _danos_por_pieza(f: Foto) -> str:
    a, b, c, d, e = (numero(round(x)) for x in f.danos)
    return f"Delante {a}, detrás {b}, izquierda {c}, derecha {d}, centro {e} por ciento."


def _r_danos(f: Foto) -> Respuesta:
    if max(f.danos) < 1:
        return Respuesta("Sin daños, coche limpio.",
                         "Ninguna pieza marca daño: delante, detrás, lados y centro a cero.")
    v = veredicto_dano(f.danos)
    zona = _zona(f.danos)
    if v == "box":
        texto = f"Daño fuerte {zona}. A boxes."
    elif v == "seguir":
        texto = f"Daño {zona}. Puedes seguir."
    else:
        texto = f"Toque {zona}. Puedes seguir."
    return Respuesta(texto, _danos_por_pieza(f))


def _r_pit(f: Foto) -> Respuesta:
    estado = estado_combustible(f.vueltas_comb, f.restantes)
    if veredicto_dano(f.danos) == "box":
        texto = "Sí, entra ya. Daño fuerte."
    elif estado == "falta":
        texto = f"Sí, hay que parar. Combustible para {vueltas(f.vueltas_comb)}."
    elif _gastadas(f):
        texto = "Conviene parar: gomas muy gastadas."
    elif estado == "llega":
        texto = "No hace falta parar por combustible."
    elif estado == "justo":
        texto = "Sin parar llegas justo."
    elif estado == "ahorra":
        texto = f"Puedes no parar: ahorra {_por_ciento(_pct_ahorro(f.vueltas_comb, f.restantes))}."
    elif estado == "autonomia":
        lead = "Entra ya. Combustible" if f.vueltas_comb <= COMB_CRITICO else "Tienes combustible"
        texto = f"{lead} para {vueltas(f.vueltas_comb)}."
    else:
        texto = "Aún no tengo consumo para decirlo."
    comb = (f"Combustible para {vueltas(f.vueltas_comb)}." if f.vueltas_comb > 0
            else "Consumo sin calcular.")
    dano = "Daño fuerte." if veredicto_dano(f.danos) == "box" else \
        "Con daño." if max(f.danos) >= 1 else "Sin daños."
    return Respuesta(texto, f"{comb} {_frase_gomas(f)} {dano}")


def _r_sector(f: Foto) -> Respuesta:
    peor = _peor_sector(f.deltas)
    if not peor:
        return Respuesta("Aún no tengo sectores completos.",
                         "Necesito una vuelta entera con los tres sectores para comparar.")
    i, perdida = peor
    texto = ("Vuelta igual a tus mejores sectores." if perdida < 0.05
             else f"Pierdes {diferencia(perdida)} en el {numero(i + 1)}.")
    partes = ", ".join(
        f"{numero(k + 1)} {'igual' if d < 50 else diferencia(d / 1000)}"
        for k, d in enumerate(f.deltas))
    return Respuesta(texto, f"Sector {partes} contra tus mejores.")


def _problema(f: Foto) -> str:
    """El único problema que merece la pena mencionar, o nada."""
    estado, sujeto = estado_gomas(f.temps, *f.rango)
    comb = estado_combustible(f.vueltas_comb, f.restantes)
    v = veredicto_dano(f.danos)
    if v == "box":
        return "Daño fuerte, a boxes."
    if comb in ("falta", "ahorra") or (comb == "autonomia" and f.vueltas_comb <= COMB_BAJO):
        return f"Combustible para {vueltas(f.vueltas_comb)}."
    if estado == "limite":
        return f"{_con_estado(estado, sujeto)}."
    if v == "seguir":
        return f"Daño {_zona(f.danos)}."
    if estado in ("calientes", "frias"):
        return f"{_con_estado(estado, sujeto)}."
    return "Gomas muy gastadas." if _gastadas(f) else ""


def _unir(partes: list[str], tipo: str, sobran) -> str:
    """Une las partes; si no caben en el presupuesto, quita las de `sobran` en
    ese orden."""
    partes = list(partes)
    for s in sobran:
        if palabras(" ".join(partes)) <= PRESUPUESTO[tipo]:
            break
        if s in partes:
            partes.remove(s)
    return " ".join(partes)


def _r_estado(f: Foto) -> Respuesta:
    partes = []
    if f.posicion > 0:
        partes.append(_may(f"{ordinal(f.posicion)}."))
    cerca = [r for r in (f.delante, f.detras) if r and r.gap < _RIVAL_RELEVANTE_S]
    rival = min(cerca, key=lambda r: r.gap) if cerca else f.delante or f.detras
    frase_rival = ""
    if rival:
        nombre = rival.nombre if rival.nombre and not rival.nombre.startswith("El ") else ""
        lado = "Delante" if rival.delante else "Detrás"
        frase_rival = (f"{nombre} a {diferencia(rival.gap)}{'' if rival.delante else ' detrás'}."
                       if nombre else f"{lado} a {diferencia(rival.gap)}.")
        partes.append(frase_rival)
    problema = _problema(f)
    if problema:
        partes.append(problema)
    # Si no cabe, sobra el rival: el puesto y el problema deciden más.
    texto = _unir(partes, "respuesta", [frase_rival]) or "Sin datos de carrera."

    det = []
    if f.posicion > 0:
        det.append(f"Vas {dicho_puesto(f.posicion)['en']} de {numero(f.coches)}.")
    det += [_gap(r) for r in (f.delante, f.detras) if r]
    if f.vueltas_comb > 0:
        det.append(f"Combustible para {vueltas(f.vueltas_comb)}.")
    estado, sujeto = estado_gomas(f.temps, *f.rango)
    if estado != "sin_dato":
        det.append(f"{_con_estado(estado, sujeto)}.")
    det.append("Daño fuerte." if veredicto_dano(f.danos) == "box" else
               "Con daño." if max(f.danos) >= 1 else "Sin daños.")
    sobran = ["Sin daños."] + [_gap(r) for r in (f.detras, f.delante) if r]
    return Respuesta(texto, _unir(det, "resumen", sobran))


def responder(kind: str, f: Foto, *, pide_grados: bool = False, lado: str = "") -> Respuesta:
    """Primero la respuesta y como mucho un dato; el resto queda en `detalle`."""
    if kind == "fuel":
        return _r_combustible(f)
    if kind == "gap":
        return _r_gap(f, lado)
    if kind == "pos":
        return _r_posicion(f)
    if kind == "tyres":
        return _r_gomas(f, pide_grados)
    if kind == "damage":
        return _r_danos(f)
    if kind == "pit":
        return _r_pit(f)
    if kind == "sector":
        return _r_sector(f)
    if kind in ("setup", "free"):
        return Respuesta(SIN_CONEXION, _r_estado(f).detalle)
    return _r_estado(f)


SIN_CONEXION = "Sin conexión con el cerebro ahora."
SIN_RESPUESTA_CORTA = "No tengo una respuesta corta fiable."


def respuesta_llm(kind: str, reply: str, prompt: str, local: Respuesta) -> Respuesta:
    """Qué se dice con lo que contestó el LLM. `local` es la versión sin LLM, que
    en las preguntas abiertas y de setup es «sin conexión»: solo vale si de
    verdad no contestó."""
    if not palabras(reply):
        return local
    corta = recortar(reply, "resumen" if kind == "setup" else "respuesta")
    if corta and kind != "setup" and cifras_inventadas(corta, prompt):
        corta = None
    if not corta:
        return (Respuesta(SIN_RESPUESTA_CORTA, local.detalle)
                if kind in ("setup", "free") else local)
    larga = recortar(reply, "resumen")
    return Respuesta(corta, larga if larga and larga != corta else local.detalle)


def conclusiones(f: Foto) -> str:
    """Contexto para el LLM: lo ya concluido, no una lista de cifras."""
    lineas = [
        f"Posición: {_r_posicion(f).detalle}",
        f"Combustible: {_r_combustible(f).texto}",
        f"Gomas: {_frase_gomas(f)}",
        f"Daños: {_r_danos(f).texto}",
    ]
    if f.delante or f.detras:
        lineas.append(f"Rivales: {_r_gap(f, '').detalle}")
    if _peor_sector(f.deltas):
        lineas.append(f"Sectores: {_r_sector(f).texto}")
    return "\n".join(lineas)


# ─── Briefing y debrief ──────────────────────────────────────────────────────

def _zona_hablable(zona: str) -> str:
    """«Variante del Rettifilo (chicane 1)» → «Variante del Rettifilo». Los
    tramos sin nombre («zona del 35-40%») no dicen nada en voz alta."""
    z = re.sub(r"\s*\([^)]*\)", "", zona or "").strip()
    return "" if z.startswith("zona del") else z


def briefing(memoria: dict, vueltas_comb: float = 0.0, restantes: Optional[int] = None) -> str:
    """UNA frase útil: si no alcanza el combustible, o lo que se sabe de él."""
    estado = estado_combustible(vueltas_comb, restantes)
    if estado == "falta":
        return "El combustible no alcanza. Hay que parar."
    if estado == "ahorra":
        return (f"El combustible no alcanza por poco. Ahorra "
                f"{_por_ciento(_pct_ahorro(vueltas_comb, restantes))}.")
    zonas = [z for z in map(_zona_hablable, memoria.get("recurring_weak_zones", [])) if z]
    if zonas:
        return f"Ojo en {zonas[-1]}: ahí sueles perder tiempo."
    sesiones = memoria.get("recent_sessions", [])
    if sesiones:
        media = {k: sum(s.get(k, 0) for s in sesiones) / len(sesiones)
                 for k in ("lockups", "off_track")}
        if media["lockups"] >= 1:
            return "Ojo a los bloqueos: te pasa a menudo, frena progresivo."
        if media["off_track"] >= 1:
            return "Ojo a los límites de pista, te has salido bastante últimamente."
    return "El combustible alcanza." if estado in ("llega", "justo") else ""


def debrief(posicion: int, zona: str = "", perdida_s: float = 0.0, caida_s: float = 0.0) -> str:
    """Resultado y UNA cosa por mejorar."""
    resultado = ("Ganaste." if posicion == 1 else
                 f"Terminas {dicho_puesto(posicion)['en']}." if posicion > 1 else
                 "Carrera terminada.")
    z = _zona_hablable(zona)
    if z and 0.05 <= perdida_s:
        return f"{resultado} A mejorar: {z}, ahí pierdes {diferencia(perdida_s)} por vuelta."
    if caida_s >= 0.5:
        return f"{resultado} A mejorar: la constancia, caíste {diferencia(caida_s)} al final."
    return f"{resultado} Buena carrera{', Julián' if posicion == 1 else ''}."


# ─── Comandos de voz sobre la radio ──────────────────────────────────────────

_COMANDOS = {
    "menos": ("habla menos", "habla un poco menos", "menos radio"),
    "mas": ("habla mas", "habla un poco mas", "mas radio"),
    "importante": ("solo lo importante", "dime solo lo importante", "habla solo lo importante",
                   "solo importante", "modo importante"),
    "normal": ("modo normal", "habla normal", "nivel normal"),
    "entrenador": ("modo entrenador", "modo coach", "entrename"),
    "detalle": ("dame detalles", "dame detalle", "mas detalle", "mas detalles", "dame mas detalle",
                "dame mas detalles", "detalles", "amplia"),
}
_FRASE_A_ORDEN = {frase: orden for orden, frases in _COMANDOS.items() for frase in frases}
_SIN_TILDES = str.maketrans("áéíóúü", "aeiouu")


def comando(texto: str) -> Optional[str]:
    """La orden sobre la radio, SOLO si la frase entera es esa orden: «¿habla
    menos el de atrás?» no cuenta."""
    t = re.sub(r"[^a-zñ ]+", " ", (texto or "").lower().translate(_SIN_TILDES))
    t = f" {' '.join(t.split())} "
    for relleno in (" por favor ", " porfa ", " oye ", " eh "):
        t = t.replace(relleno, " ")
    return _FRASE_A_ORDEN.get(t.strip())


def ajustar_nivel(actual: str, orden: str) -> str:
    i = NIVELES.index(actual)
    if orden == "menos":
        return NIVELES[max(0, i - 1)]
    if orden == "mas":
        return NIVELES[min(len(NIVELES) - 1, i + 1)]
    return orden if orden in NIVELES else actual
