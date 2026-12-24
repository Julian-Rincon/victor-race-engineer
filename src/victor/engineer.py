#!/usr/bin/env python3
"""
Victor — AC Race Engineer v3
GridFather + Crew Chief + DRE parity, Linux native.

Features:
  • Spotter (car left/right/clear/still there) — deterministic, <150ms, no LLM
  • Blue flag detection
  • Pre-race briefing (setup, fuel, compound recommendation by track)
  • Gap mode + position alerts in natural language (not "P3/12")
  • Rival closing speed
  • Fuel / tyre temp / tyre wear / damage alerts
  • Pit stop strategy (window, fuel calc, tire change advice)
  • Damage detection (aerodinámica, suspensión, carrocería)
  • Sector delta analysis
  • Race finish announcement
  • Full voice command set (mute, unmute, repeat, status, fuel, gap, pit, tyres, daño)
  • Conversational free-form queries → Groq LLM
"""

from __future__ import annotations

import json
import math
import os
import queue
import random
import sys
import tempfile
import threading
import time
import wave
from collections import deque, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import requests
from piper.voice import PiperVoice

import victor_brain
import victor_config as cfg
import victor_corner
import victor_duck
import victor_ears
import victor_memory
import victor_radio as radio
import victor_wake

# ─── Configuration ──────────────────────────────────────────────────────────────

PIPER_MODEL  = str(cfg.PIPER_MODEL_PATH)
_AC_BRIDGE_DIR = Path.home() / ".local/share/Steam/steamapps/common/assettocorsa/apps/python/ACEngineer"
_REPO_ROOT     = Path(__file__).resolve().parents[2]
_NATIVE_DIR    = _REPO_ROOT / "native"
# SHM reader (ac_shm_reader.exe via Wine) writes next to the exe — always writable.
# El exe vive en native/, así que sus JSON salen ahí (ver ac_shm_reader.c: GetModuleFileNameA).
TELEM_FAST_SHM  = str(_NATIVE_DIR / "ac_telemetry_fast.json")
TELEM_SLOW_SHM  = str(_NATIVE_DIR / "ac_telemetry_slow.json")
# ACEngineer.py widget bridge writes here — fallback (widget must be open in AC)
TELEM_FAST_BRIDGE = str(_AC_BRIDGE_DIR / "ac_telemetry_fast.json")
TELEM_SLOW_BRIDGE = str(_AC_BRIDGE_DIR / "ac_telemetry_slow.json")
# Active paths — resolved at runtime in the telemetry loop
TELEM_FAST   = TELEM_FAST_SHM
TELEM_SLOW   = TELEM_SLOW_SHM

# Cerebro multi-backend (Groq → Cerebras → NVIDIA → Gemini) — reemplaza al Groq-only
# de v6. Sin Ollama a propósito: Victor solo corre durante juegos, y el modelo local
# consume ~5GB de VRAM que ya casi se agota con el juego + stack gráfico (ver
# incidente de freeze del 2026-07-03 en la memoria de NEXUS).
_brain = victor_brain.VictorBrain()
_corner = victor_corner.CornerDetector()
_corner_map = victor_corner.CornerMap()
_AC_ROOT = _AC_BRIDGE_DIR.parents[2]          # .../steamapps/common/assettocorsa
_ducker = victor_duck.Ducker(level=cfg.DUCK_LEVEL, **({"apps": cfg.DUCK_APPS} if cfg.DUCK_APPS else {}))
GROQ_API_KEY = cfg.GROQ_API_KEY  # usado solo para el chequeo de warning en main()

# Audio
SAMPLE_RATE      = 16000
CHUNK_FRAMES     = 512        # = frame nativo de Silero VAD v5 (32ms @ 16kHz)
VOICE_AMP_MIN    = 500        # minimum RMS to start recording (floor for calibration)
SILENCE_AMP_MIN  = 90         # minimum RMS for silence detection (floor for calibration)
SILENCE_SECS     = 2.0        # silence duration before stopping recording
MAX_REC_SECS     = 12
PRE_CHUNKS       = 8
TTS_MIC_SUPPRESS = 2.5        # seconds after TTS ends to ignore mic
MIC_DEVICE_INDEX: Optional[int] = 12   # cAVS Digital Microphone (PipeWire) — activo cuando AC corre
MIN_VOICE_CHUNKS = 4          # consecutive above-threshold chunks before recording starts (~0.26s)
MIN_REC_CHUNKS   = 8          # minimum chunks for a valid recording (~0.52s)

# Spotter
SPOTTER_STILL_SECS  = 4.0     # seconds between "still there" calls
# v6 — overlap métrico estilo CrewChief (NoisyCartesianCoordinateSpotter):
SPOTTER_ZONE_M         = 20.0  # solo considerar rivales a <20 m (trackZoneToConsider)
SPOTTER_CAR_LEN_M      = 4.5   # largo de coche → overlap longitudinal real
SPOTTER_BEHIND_EXTRA_M = 0.9   # margen extra hacia atrás (aviso más temprano)
SPOTTER_LAT_MAX_M      = 3.6   # separación lateral máx para considerarlo "al lado"
SPOTTER_CONFIRM_S      = 0.15  # confirmación antes de anunciar (anti-jitter)
SPOTTER_CLEAR_S        = 0.8   # retardo antes de cantar "despejado"

# Alert thresholds
# Bloqueo de frenos: umbrales de primera pasada, sin calibrar con datos reales
# todavía (a diferencia del VAD, que sí tiene tools/teach_victor.py). wheelSlip
# de AC ronda 1-4 bajo agarre normal en frenada fuerte; bloqueo sostenido lo
# dispara mucho más alto porque la rueda deja de rodar mientras el auto sigue
# a velocidad. Ajustar si da falsos positivos/negativos en pista real.
LOCKUP_SLIP_THRESHOLD  = 6.0
LOCKUP_BRAKE_THRESHOLD = 0.3
OFF_TRACK_WHEELS_WARN  = 2  # de 4 ruedas fuera de pista

TYRE_TEMP_WARN   = 95.0
TYRE_TEMP_CRIT   = 105.0
DAMAGE_WARN       = radio.DANO_AVISO   # daño que ya se avisa (escala 0-100)
CONTROLLER_MODE  = True        # True = mando/stick coaching (vs. volante)

# AC session types (from ACSData.cs AC_SESSION_TYPE enum)
SESSION_NAMES = {
    -1: "desconocida",
    0:  "Práctica",
    1:  "Clasificación",
    2:  "Carrera",
    3:  "Hotlap",
    4:  "Time Attack",
    5:  "Drift",
    6:  "Drag",
}

def _session_name(s: int) -> str:
    return SESSION_NAMES.get(s, f"sesión {s}")

def _is_timed_session(s: int) -> bool:
    """True for sessions where lap times / sector coaching matter."""
    return s in (0, 1, 2, 3, 4)

# Cooldowns de eventos (s). Lo que se repite o no de lo DICHO lo lleva
# radio.Memoria: solo vuelve si empeoró o pasó mucho.
COOLDOWN: dict[str, float] = {
    "session_brief": 999.0, "crash_reaction": 8.0,
    "dirty_move":   15.0,   "midlap_proj":    35.0,
    "brake_lockup": 15.0,   "off_track":      45.0,
}

# ─── Mini-sector coaching ────────────────────────────────────────────────────────
_N_ZONES = 20   # divide spline 0-1 into 20 zones (~5% each)

# Zone name hints per track — mapped as (start%, end%) → label
# Used to give the LLM location context when reporting time losses
ZONE_HINTS: dict[str, list[tuple[float, float, str]]] = {
    "monza": [
        (0.05, 0.20, "Variante del Rettifilo (chicane 1)"),
        (0.20, 0.33, "Curva Grande"),
        (0.33, 0.46, "Variante della Roggia (chicane 2)"),
        (0.46, 0.62, "Lesmo 1 y Lesmo 2"),
        (0.62, 0.78, "Variante Ascari (chicane 3)"),
        (0.78, 1.00, "Curva Parabolica"),
    ],
    "spa": [
        (0.02, 0.14, "La Source"),
        (0.14, 0.28, "Eau Rouge y Raidillon"),
        (0.28, 0.50, "Pouhon y sector medio"),
        (0.50, 0.68, "Stavelot y Blanchimont"),
        (0.68, 0.90, "Bus Stop chicane"),
    ],
    "ks_nordschleife": [
        (0.00, 0.12, "Hatzenbach y Hocheichen"),
        (0.12, 0.25, "Quiddelbacher Höhe y Flugplatz"),
        (0.25, 0.40, "Schwedenkreuz y Aremberg"),
        (0.40, 0.55, "Fuchsröhre y Adenauer Forst"),
        (0.55, 0.70, "Metzgesfeld y Kallenhard"),
        (0.70, 0.85, "Karussell y Hohe Acht"),
        (0.85, 1.00, "Döttinger Höhe y Mercedes Arena"),
    ],
    "ks_silverstone": [
        (0.02, 0.15, "Copse"),
        (0.15, 0.35, "Maggots, Becketts y Chapel"),
        (0.35, 0.55, "Hangar Straight y Stowe"),
        (0.55, 0.75, "Club y Abbey"),
        (0.75, 0.95, "Bridge y Priory"),
    ],
    "mugello": [
        (0.05, 0.22, "San Donato y Luco"),
        (0.22, 0.42, "Poggio Secco y Materassi"),
        (0.42, 0.60, "Borgo San Lorenzo"),
        (0.60, 0.78, "Casanova y Savelli"),
        (0.78, 0.95, "Arrabiata 1, 2 y Bucine"),
    ],
    "imola": [
        (0.05, 0.22, "Tamburello y Villeneuve"),
        (0.22, 0.40, "Tosa y Piratella"),
        (0.40, 0.58, "Acque Minerali"),
        (0.58, 0.78, "Variante Alta"),
        (0.78, 0.95, "Rivazza 1 y 2"),
    ],
    "ks_barcelona": [
        (0.03, 0.18, "T1 y T2"),
        (0.18, 0.38, "T3, T4 y T5 (sector medio)"),
        (0.38, 0.58, "T7 y T8 (La Caixa)"),
        (0.58, 0.78, "T9 y T10 (Campsa)"),
        (0.78, 0.95, "T12, T13 y T14 (sector final)"),
    ],
    "ks_red_bull_ring": [
        (0.02, 0.20, "T1 (Castrol)"),
        (0.20, 0.50, "T2 y recta larga"),
        (0.50, 0.78, "T3 (Remus) y T4"),
        (0.78, 0.98, "T5, T6 y T7"),
    ],
    "ks_zandvoort": [
        (0.02, 0.18, "Tarzanbocht (T1)"),
        (0.18, 0.40, "Hugenholtzbocht y sector medio"),
        (0.40, 0.62, "Scheivlak"),
        (0.62, 0.82, "Hugenholtz banking"),
        (0.82, 0.98, "Audi S y Zandvoortse bocht"),
    ],
    "ks_laguna_seca": [
        (0.02, 0.18, "T1 y T2"),
        (0.18, 0.40, "T3, T4 y T5"),
        (0.40, 0.62, "T6 y T7"),
        (0.62, 0.80, "The Corkscrew (T8-T8A)"),
        (0.80, 0.98, "T9, T10 y T11"),
    ],
}

# Spline ranges where Victor silences non-critical messages (heavy braking zones).
# Wrap-around entries (start > end) straddle the 0/1 boundary (start/finish line).
BRAKING_ZONES: dict[str, list[tuple[float, float]]] = {
    "ks_red_bull_ring":  [(0.96, 0.06), (0.45, 0.53), (0.72, 0.80)],
    "monza":             [(0.02, 0.10), (0.34, 0.41), (0.62, 0.70)],
    "spa":               [(0.01, 0.07), (0.47, 0.54), (0.66, 0.74)],
    "imola":             [(0.03, 0.10), (0.19, 0.26), (0.55, 0.62), (0.77, 0.84)],
    "ks_silverstone":    [(0.93, 0.06), (0.73, 0.80), (0.85, 0.93)],
    "mugello":           [(0.03, 0.10), (0.38, 0.46), (0.75, 0.83)],
    "ks_barcelona":      [(0.97, 0.05), (0.30, 0.38), (0.55, 0.63)],
    "ks_nordschleife":   [(0.00, 0.04), (0.18, 0.22), (0.38, 0.42), (0.66, 0.70)],
    "ks_zandvoort":      [(0.96, 0.06), (0.35, 0.43), (0.60, 0.68)],
    "ks_laguna_seca":    [(0.97, 0.06), (0.38, 0.46), (0.62, 0.70)],
    "ks_brands_hatch":   [(0.97, 0.06), (0.18, 0.25), (0.52, 0.60)],
    "ks_highlands":      [(0.02, 0.10), (0.45, 0.53)],
    "rt_suzuka":         [(0.95, 0.05), (0.35, 0.43), (0.68, 0.76)],
    "cota":              [(0.97, 0.06), (0.37, 0.44), (0.62, 0.70)],
}

# ─── Track & car knowledge base ─────────────────────────────────────────────────

# Keys match AC's getTrackName() output (folder names).
# downforce: "minimum"|"low"|"medium"|"medium-high"|"high"|"maximum"
# type: "high_speed"|"balanced"|"technical"|"street_circuit"|"endurance"|"drift"
TRACK_DB: dict[str, dict] = {
    "monza": {
        "display": "Monza", "length_m": 5793, "country": "Italia",
        "type": "high_speed", "downforce": "minimum", "tyre_wear": "low",
        "notes": (
            "Pista de velocidad máxima. ALERÓN AL MÍNIMO para top speed — "
            "cada click de ala trasera cuesta ~0.15s en la recta. "
            "Tres frenadas exigentes: T1 (Rettifilo), Lesmo, Variante Ascari. "
            "Slipstream crítico en carrera. Poco desgaste de neumáticos."
        ),
    },
    "ks_monza66": {
        "display": "Monza 1966", "length_m": 10000, "country": "Italia",
        "type": "high_speed", "downforce": "minimum", "tyre_wear": "low",
        "notes": "Versión histórica con óvalos. Velocidades extremas. Alerón cero o mínimo.",
    },
    "spa": {
        "display": "Spa-Francorchamps", "length_m": 7004, "country": "Bélgica",
        "type": "balanced", "downforce": "medium", "tyre_wear": "medium",
        "notes": (
            "Circuito balanceado. Eau Rouge/Raidillon exige buen balance delantero. "
            "Clima muy variable — tener neumáticos de lluvia preparados. "
            "Pouhon y Blanchimont se toman a fondo. S1 técnico, S2 ultra rápido."
        ),
    },
    "ks_nordschleife": {
        "display": "Nürburgring Nordschleife", "length_m": 20832, "country": "Alemania",
        "type": "endurance", "downforce": "medium", "tyre_wear": "high",
        "notes": (
            "25 km de variedad total. Setup balanceado para todo tipo de curvas. "
            "Muy exigente con frenos y neumáticos — stints de 8-10 min. "
            "Conducción conservadora en secciones estrechas. Alto riesgo de daños."
        ),
    },
    "fn_nurburgring": {
        "display": "Nürburgring Nordschleife (mod)", "length_m": 20832, "country": "Alemania",
        "type": "endurance", "downforce": "medium", "tyre_wear": "high",
        "notes": "Layout alternativo del Nordschleife. Mismas características.",
    },
    "ks_nurburgring": {
        "display": "Nürburgring GP", "length_m": 5148, "country": "Alemania",
        "type": "technical", "downforce": "medium", "tyre_wear": "medium",
        "notes": (
            "GP moderno del Nürburgring. Mix de curvas lentas y rápidas. "
            "Bus Stop chicane: freno tardío. T1 es el punto clave de adelantamiento."
        ),
    },
    "ks_barcelona": {
        "display": "Circuit de Barcelona-Catalunya", "length_m": 4655, "country": "España",
        "type": "balanced", "downforce": "high", "tyre_wear": "high",
        "notes": (
            "Pista de referencia para setup. ALTO DESGASTE trasero especialmente. "
            "Sector 3 técnico con curvas lentas — balance de sobreviraje crítico. "
            "Presiones delanteras más bajas para mejorar respuesta en chicane."
        ),
    },
    "ks_silverstone": {
        "display": "Silverstone", "length_m": 5901, "country": "Gran Bretaña",
        "type": "high_speed", "downforce": "medium-high", "tyre_wear": "medium",
        "notes": (
            "Rápido y fluido. Copse y Maggots-Becketts exigen carga alta. "
            "Suelo liso — setup más rígido posible. Buen agarre todo el circuito."
        ),
    },
    "ks_silverstone1967": {
        "display": "Silverstone 1967", "length_m": 4710, "country": "Gran Bretaña",
        "type": "high_speed", "downforce": "low", "tyre_wear": "low",
        "notes": "Layout histórico corto. Alta velocidad, pocas curvas.",
    },
    "mugello": {
        "display": "Mugello", "length_m": 5245, "country": "Italia",
        "type": "high_speed", "downforce": "high", "tyre_wear": "high",
        "notes": (
            "Circuito fluido con curvas de alta velocidad encadenadas. "
            "Alta carga aerodinámica OBLIGATORIA. Casanova-Savelli y Arrabiata son comprometidas. "
            "Alto desgaste de neumáticos traseros por las curvas de alta velocidad."
        ),
    },
    "imola": {
        "display": "Imola", "length_m": 4909, "country": "Italia",
        "type": "technical", "downforce": "medium-high", "tyre_wear": "medium",
        "notes": (
            "Técnico y estrecho. Pocas zonas de adelantamiento. "
            "Acque Minerali y Rivazza: buen balance de frenada. "
            "Superficie irregular — configurar rebote del amortiguador."
        ),
    },
    "acu_bathurst": {
        "display": "Bathurst (Mt. Panorama)", "length_m": 6213, "country": "Australia",
        "type": "technical", "downforce": "medium", "tyre_wear": "high",
        "notes": (
            "Montañoso y muy técnico. The Mountain: confianza total. "
            "Skyline es a ciegas. Conrod Straight a fondo. "
            "Frenos muy exigidos — gestionar temperatura. Suspensión suave por los cambios de elevación."
        ),
    },
    "cota": {
        "display": "Circuit of the Americas", "length_m": 5513, "country": "USA",
        "type": "balanced", "downforce": "high", "tyre_wear": "medium",
        "notes": (
            "Mix de curvas rápidas (S-curves S1) y lentas (S3). "
            "T1 ciega y muy comprimida — frenar tarde. "
            "S-curves exigen máxima carga, hairpin T12 exige máxima tracción."
        ),
    },
    "ks_laguna_seca": {
        "display": "Laguna Seca", "length_m": 3602, "country": "USA",
        "type": "technical", "downforce": "medium", "tyre_wear": "medium",
        "notes": (
            "El Corkscrew (T8-T8A) es el punto diferencial — ciego, gran descenso. "
            "Circuito técnico y corto. Poco espacio para errores. "
            "Bajo consumo de combustible por la longitud."
        ),
    },
    "ks_red_bull_ring": {
        "display": "Red Bull Ring", "length_m": 4326, "country": "Austria",
        "type": "high_speed", "downforce": "medium", "tyre_wear": "low",
        "notes": (
            "Circuito corto y rápido. T1 y T3 son los puntos clave. "
            "Bajo desgaste — carreras cortas o sin pitstop. Poco combustible necesario."
        ),
    },
    "ks_zandvoort": {
        "display": "Zandvoort", "length_m": 4307, "country": "Holanda",
        "type": "technical", "downforce": "high", "tyre_wear": "medium-high",
        "notes": (
            "Curvas peraltadas (Hugenholtz). Muy técnico, poco margen para errores. "
            "Alto agarre pero desgaste elevado por el peralte. "
            "Adelantamiento difícil — clasificación es clave."
        ),
    },
    "ks_brands_hatch": {
        "display": "Brands Hatch", "length_m": 3916, "country": "Gran Bretaña",
        "type": "technical", "downforce": "medium-high", "tyre_wear": "medium",
        "notes": (
            "Histórico con elevaciones pronunciadas. Paddock Hill Bend a ciegas. "
            "Druids muy lento — tracción crítica. Poca superficie — neumático frío."
        ),
    },
    "ks_vallelunga": {
        "display": "Vallelunga", "length_m": 3000, "country": "Italia",
        "type": "technical", "downforce": "medium", "tyre_wear": "low",
        "notes": "Técnica y estrecha. Pocas oportunidades de adelantamiento. Muy corta.",
    },
    "macau": {
        "display": "Macau Guia", "length_m": 6102, "country": "Macao",
        "type": "street_circuit", "downforce": "low", "tyre_wear": "high",
        "notes": (
            "Circuito urbano extremadamente estrecho. UNA sola línea de carrera. "
            "Lisboa Bend es icónico. Setup conservador — alto riesgo de accidentes. "
            "Frenadas largas por el asfalto de calle."
        ),
    },
    "magione": {
        "display": "Magione", "length_m": 2507, "country": "Italia",
        "type": "technical", "downforce": "medium", "tyre_wear": "low",
        "notes": "Pista corta y técnica. Ideal para entrenar y ajustar setup rápidamente.",
    },
    "lemans_2017": {
        "display": "Le Mans", "length_m": 13626, "country": "Francia",
        "type": "endurance", "downforce": "minimum", "tyre_wear": "medium",
        "notes": (
            "La pista de resistencia por excelencia. Hunaudières a 330+ km/h. "
            "ALERÓN MÍNIMO para top speed. Stints muy largos (~45-55 km). "
            "Chicanes de las Hunaudières son críticas — no cortarlas."
        ),
    },
    "rt_suzuka": {
        "display": "Suzuka", "length_m": 5807, "country": "Japón",
        "type": "high_speed", "downforce": "high", "tyre_wear": "medium-high",
        "notes": (
            "Figura 8 icónica. S-Curves exigen MÁXIMA carga aerodinámica. "
            "130R y Degner a fondo con buena configuración. "
            "Spoon Curve muy técnica. Alto desgaste neumático trasero izquierdo."
        ),
    },
    "daytona_2017": {
        "display": "Daytona", "length_m": 4023, "country": "USA",
        "type": "high_speed", "downforce": "minimum", "tyre_wear": "low",
        "notes": (
            "Oval + road course. Bancos en los óvalos permiten mayor velocidad. "
            "Slipstream CRÍTICO en oval. Road course técnico antes del oval."
        ),
    },
    "algarve_international_circuit": {
        "display": "Algarve International Circuit", "length_m": 4300, "country": "Portugal",
        "type": "technical", "downforce": "medium", "tyre_wear": "medium",
        "notes": "Grandes cambios de elevación. Técnica y ondulada. Suspensión suave.",
    },
    "ks_highlands": {
        "display": "Highlands Park", "length_m": 4500, "country": "Nueva Zelanda",
        "type": "balanced", "downforce": "medium", "tyre_wear": "medium",
        "notes": "Pista con vistas panorámicas. Mix balanceado de curvas rápidas y lentas.",
    },
    "ks_black_cat_county": {
        "display": "Black Cat County", "length_m": 2000, "country": "USA",
        "type": "technical", "downforce": "low", "tyre_wear": "low",
        "notes": "Pista corta de tipo autocross. Para entrenar.",
    },
    "rt_sebring": {
        "display": "Sebring", "length_m": 6020, "country": "USA",
        "type": "endurance", "downforce": "medium", "tyre_wear": "high",
        "notes": (
            "Superficie EXTREMADAMENTE irregular — muy exigente con suspensión. "
            "Alto desgaste de neumáticos. Circuito histórico de resistencia."
        ),
    },
    "fuji_speedway_mts": {
        "display": "Fuji Speedway", "length_m": 4563, "country": "Japón",
        "type": "high_speed", "downforce": "low", "tyre_wear": "low",
        "notes": "Recta enorme de 1.5 km. Bajo downforce en la recta, Hairpin muy lento.",
    },
    "lilski_watkins_glen": {
        "display": "Watkins Glen", "length_m": 5435, "country": "USA",
        "type": "balanced", "downforce": "medium", "tyre_wear": "medium",
        "notes": "Clásico americano fluido. Boot section técnica. Bus Stop de adelantamiento.",
    },
    "the_isle_of_man_tt": {
        "display": "Isle of Man TT", "length_m": 60720, "country": "Isle of Man",
        "type": "endurance", "downforce": "low", "tyre_wear": "very_high",
        "notes": (
            "Circuito urbano de 60 km — más largo del mundo. "
            "Solo para coches con mucha autonomía de combustible. Setup conservador."
        ),
    },
    "trento-bondone": {
        "display": "Trento-Bondone", "length_m": 17619, "country": "Italia",
        "type": "endurance", "downforce": "medium", "tyre_wear": "high",
        "notes": "Hillclimb de montaña (17.6 km). Una sola dirección. Balance delantero.",
    },
    "tocancipa": {
        "display": "Tocancipá", "length_m": 2000, "country": "Colombia",
        "type": "technical", "downforce": "medium", "tyre_wear": "medium",
        "notes": "Pista técnica colombiana corta.",
    },
    "highforce": {
        "display": "Highforce", "length_m": 2500, "country": "Gales",
        "type": "technical", "downforce": "medium", "tyre_wear": "medium",
        "notes": "Pequeño circuito galés técnico.",
    },
    "drift": {
        "display": "Drift Area", "length_m": 905, "country": "Japón",
        "type": "drift", "downforce": "low", "tyre_wear": "very_high",
        "notes": "Zona de drift. Setup para sobreviraje máximo. Diferencial bloqueado.",
    },
}

# Car type profiles — each maps to fuel/km estimate + setup notes
CAR_PROFILES: dict[str, dict] = {
    "formula": {
        "label": "Monoplaza / Fórmula",
        "fuel_per_km": 0.35,
        "downforce": "máxima",
        "tyre_range": "80-110°C",
        "setup_guide": (
            "Extremadamente sensible al balance. ABS/TC generalmente no disponibles. "
            "Presiones: 18-22 psi (dependiendo del compuesto). "
            "Diferencial muy sensible — ajustar en coast/power separadamente. "
            "Carga aerodinámica máxima salvo en Monza/Le Mans."
        ),
    },
    "gt3": {
        "label": "GT3",
        "fuel_per_km": 0.38,
        "downforce": "alta",
        "tyre_range": "75-95°C",
        "setup_guide": (
            "ABS y TC configurables por el piloto. Compuesto DHF/DH para lluvia. "
            "Presiones delanteras: 27-29 psi. Traseras: 28-30 psi. "
            "Alerón trasero: ajustar según pista (Monza=mínimo, Mugello=máximo). "
            "Diferencial de rampa: 45-60°. Altura mínima sin dar fondo."
        ),
    },
    "gte": {
        "label": "GTE / GT2",
        "fuel_per_km": 0.36,
        "downforce": "alta",
        "tyre_range": "70-90°C",
        "setup_guide": (
            "Similar a GT3 pero énfasis en eficiencia para stints largos. "
            "Compuesto más duro para resistencia. Presiones: 26-29 psi. "
            "Balance de freno ligeramente trasero para estabilidad."
        ),
    },
    "lmp2": {
        "label": "LMP2 / Prototipo",
        "fuel_per_km": 0.30,
        "downforce": "muy alta",
        "tyre_range": "65-85°C",
        "setup_guide": (
            "Coche de alta carga aerodinámica. Muy sensible al balance delantero. "
            "Frenos de carbono — necesitan 2-3 vueltas de calentamiento. "
            "Stints de 30-35 km. Presiones: 22-26 psi. "
            "Altura mínima para maximizar efecto suelo."
        ),
    },
    "lmh": {
        "label": "LMH / LMDh / Hypercar",
        "fuel_per_km": 0.27,
        "downforce": "máxima activa",
        "tyre_range": "65-85°C",
        "setup_guide": (
            "Sistema híbrido — gestionar el deploy en salidas de curva. "
            "Stints muy largos (40-55 km). Eficiencia energética es clave. "
            "Mapa de motor: gestionar el ahorro de combustible en rectas. "
            "Presiones: 22-26 psi."
        ),
    },
    "street": {
        "label": "Coche de calle",
        "fuel_per_km": 0.48,
        "downforce": "mínima",
        "tyre_range": "60-85°C",
        "setup_guide": (
            "Setup conservador. ABS y TC al máximo para seguridad. "
            "Suspensión cómoda — no tan rígida como en competición. "
            "Neumáticos de calle: calentar progresivamente."
        ),
    },
    "supercar": {
        "label": "Supercar / Hypercar",
        "fuel_per_km": 0.52,
        "downforce": "media-alta",
        "tyre_range": "70-95°C",
        "setup_guide": (
            "Alta potencia. TC ajustado para la traction requerida. "
            "Suspensión rígida para buena respuesta. "
            "Conducción delicada en salida de curvas — evitar sobreaceleración."
        ),
    },
    "vintage": {
        "label": "Clásico / Vintage",
        "fuel_per_km": 0.52,
        "downforce": "mínima o nula",
        "tyre_range": "55-80°C",
        "setup_guide": (
            "SIN ABS ni TC electrónico — conducción 100% mecánica. "
            "Neumáticos de época muy sensibles al desequilibrio. "
            "Frenadas muy progresivas. Mantenimiento de presiones crítico."
        ),
    },
    "drift": {
        "label": "Drift",
        "fuel_per_km": 0.60,
        "downforce": "baja trasera / alta delantera",
        "tyre_range": "80-120°C",
        "setup_guide": (
            "Setup para sobreviraje controlado. Diferencial trasero bloqueado. "
            "TC desactivado o al mínimo. Freno de mano conectado. "
            "Camber trasero: -2 a -3°."
        ),
    },
    "gt_touring": {
        "label": "GT Turismo / Touring",
        "fuel_per_km": 0.42,
        "downforce": "media",
        "tyre_range": "70-90°C",
        "setup_guide": (
            "Balance entre manejo y estabilidad. ABS/TC disponibles. "
            "Presiones: 27-30 psi. Alerón ajustado a la pista."
        ),
    },
}


def _build_car_db() -> dict[str, dict]:
    """Read AC's ui_car.json for every installed car. Returns {car_id: {name, class, tags}}."""
    ac_cars = (Path.home() /
               ".local/share/Steam/steamapps/common/assettocorsa/content/cars")
    db: dict[str, dict] = {}
    if not ac_cars.exists():
        return db
    for car_dir in ac_cars.iterdir():
        ui = car_dir / "ui" / "ui_car.json"
        if not ui.exists():
            continue
        try:
            with ui.open(encoding="utf-8", errors="replace") as f:
                d = json.load(f)
            db[car_dir.name] = {
                "name":  d.get("name", car_dir.name),
                "class": d.get("class", ""),
                "tags":  [str(t).lower() for t in d.get("tags", [])],
            }
        except Exception:
            pass
    return db


def _classify_car(car_id: str) -> str:
    """Classify car ID into a CAR_PROFILES key."""
    info = _car_db.get(car_id, {})
    cls  = info.get("class", "").strip().upper()
    tags = info.get("tags", [])  # already lowercased strings in _build_car_db
    cid  = car_id.lower()

    # ── LMH / LMDh FIRST — must precede lmp2 because LMDh cars carry both tags ──
    if any(t in tags for t in ("lmh", "lmdh", "hypercar", "gtp")) \
            or cls in ("LMH", "LMDH") \
            or any(k in cid for k in ("_499p", "gr010__", "scg007", "peugeot_9x8",
                                      "cadillac_v", "fsr_vandervell", "trr_bmw",
                                      "trr_toyota", "trr_peugeot", "yzd_cadillac")) \
            or cid.startswith(("lmh_", "lmdh_")):
        return "lmh"

    # ── GT3 ──
    if "gt3" in tags or cls == "GT3" \
            or "_gt3" in cid or cid.endswith("_gt3") \
            or any(k in cid for k in ("_lms", "_lms_2016")):
        return "gt3"

    # ── GTE / GT2 ──
    if any(t in tags for t in ("gte", "gt2")) or cls in ("GTE", "GT") \
            or "_gte" in cid or "_gt2" in cid \
            or any(k in cid for k in ("_488_gte", "_458_gt2", "_458_s3",
                                       "urd_michigan_egt", "urd_darche_egt",
                                       "urd_amr_egt", "urd_michigan_gtd",
                                       "rss_gtm_")):
        return "gte"

    # ── LMP2 ──
    if "lmp2" in tags or cls == "LMP2" \
            or "lmp2" in cid \
            or any(k in cid for k in ("oreca", "urd_loire", "yzd_oreca")):
        return "lmp2"

    # ── Formula / single-seater ──
    if any(k in cid for k in ("formula", "tatuus", "vrc_formula", "formula_ultra",
                               "ks_formula_", "ks_f1_", "lotus_49", "lotus_98t",
                               "ferrari_312_67", "ks_ferrari_312_67")):
        return "formula"

    # ── Drift ──
    if "drift" in cid or "drift" in tags:
        return "drift"

    # ── Vintage / classic ──
    if any(k in cid for k in ("boss_302", "boss_429", "mustang_mach1",
                               "ferrari_312t", "ferrari_250", "lotus_49",
                               "shelby_cobra", "bmw_m3_e30_dtm", "bmw_m3_e30_gra",
                               "ks_alfa_romeo_155", "ferrari_312_")):
        return "vintage"

    # ── Supercar / hypercar de calle ──
    if any(k in cid for k in ("valkyrie", "zonda_r", "599xxevo", "laferrari",
                               "pagani", "ruf_yellow", "p4-5", "ferrari_f40",
                               "ferrari_laferrari", "aston_martin_valkyrie",
                               "nohesi_lamborghini_svj", "nohesi_lamborghini_urus",
                               "cky_porsche992", "nohesituned")):
        return "supercar"

    # ── AC class field (for cars in DB) ──
    if cls == "RACE":
        return "gt3"     # default race class = GT3-like
    if cls in ("STREET", "TUNING", "TRACK"):
        if any(k in cid for k in ("lamborghini", "pagani", "ferrari_f40",
                                   "laferrari", "ruf_", "p4-5")):
            return "supercar"
        return "street"

    return "street"  # safe default


def _get_setup_context(car_id: str, track_id: str, track_layout: str,
                       fuel_loaded: float, tyre_compound: str,
                       time_left: float, track_len_m: float) -> str:
    """Build rich context string for the pre-race Groq prompt."""
    car_type   = _classify_car(car_id)
    car_info   = _car_db.get(car_id, {})
    car_name   = car_info.get("name", car_id)
    car_prof   = CAR_PROFILES.get(car_type, CAR_PROFILES["street"])

    # Track lookup: try exact key, then strip ks_ prefix, then partial match
    tdb = TRACK_DB.get(track_id)
    if tdb is None:
        alt = track_id.replace("ks_", "")
        tdb = next((v for k, v in TRACK_DB.items() if alt in k or k in track_id), None)

    if tdb:
        track_name   = tdb["display"]
        track_len_m  = tdb.get("length_m", track_len_m) or track_len_m
        downforce    = tdb["downforce"]
        track_type   = tdb["type"]
        track_notes  = tdb["notes"]
    else:
        track_name   = track_id
        downforce    = "media"
        track_type   = "desconocido"
        track_notes  = ""

    layout_str = f"/{track_layout}" if track_layout else ""
    fuel_per_km = car_prof["fuel_per_km"]

    # Estimate laps and fuel needed
    if time_left > 0 and track_len_m > 100:
        # Approximate lap time from avg GT3 pace — Groq will refine
        est_laps = max(1, int(time_left * 60 / (track_len_m / 1000 * 60 / (car_prof["fuel_per_km"] * 200))))
    else:
        est_laps = 0

    if track_len_m > 100:
        fuel_per_lap = fuel_per_km * (track_len_m / 1000)
        if est_laps > 0:
            fuel_needed  = fuel_per_lap * est_laps * 1.05   # +5% margin
            fuel_margin  = fuel_loaded - fuel_needed
            fuel_calc = (
                f"Consumo estimado {fuel_per_lap:.1f}L/vuelta × {est_laps} vueltas "
                f"≈ {fuel_needed:.0f}L necesarios "
                f"({'SUFICIENTE +' + f'{fuel_margin:.0f}L' if fuel_margin >= 0 else 'INSUFICIENTE ' + f'{abs(fuel_margin):.0f}L cortó'})."
            )
        else:
            fuel_calc = f"Consumo estimado {fuel_per_lap:.1f}L/vuelta para este coche en esta pista."
    else:
        fuel_calc = f"Sin longitud de pista — consumo estimado ~{fuel_per_km:.2f}L/km para {car_prof['label']}."

    ctx = (
        f"COCHE: {car_name} [{car_prof['label']}]\n"
        f"  Setup tipo: {car_prof['downforce']} downforce | Rango neumático óptimo: {car_prof['tyre_range']}\n"
        f"  {car_prof['setup_guide']}\n\n"
        f"PISTA: {track_name}{layout_str} ({tdb['country'] if tdb else '?'}, {int(track_len_m)}m)\n"
        f"  Tipo: {track_type} | Carga aerodinámica recomendada: {downforce}\n"
        f"  {track_notes}\n\n"
        f"SESIÓN:\n"
        f"  Combustible cargado: {fuel_loaded:.1f}L | Compuesto: {tyre_compound or 'no especificado'}\n"
        f"  {f'Tiempo disponible: {int(time_left/60)} min' if time_left > 0 else 'Carrera por vueltas (sin límite de tiempo)'}\n"
        f"  {fuel_calc}"
    )
    return ctx, car_type, car_prof["label"]


# ─── Shared state ────────────────────────────────────────────────────────────────

@dataclass
class Telemetry:
    speed: float = 0.0;       rpm: float = 0.0;       gear: int = 0
    fuel: float = 0.0;        fuel_laps: float = 0.0
    lap: int = 0
    lap_time_ms: float = 0.0; best_lap_ms: float = 0.0; last_lap_ms: float = 0.0
    position: int = 0;        cars: int = 1
    track: str = "";           track_layout: str = ""
    car: str = "";             session: int = -1
    tyre_compound: str = ""
    tyre_fl: float = 0.0;     tyre_fr: float = 0.0
    tyre_rl: float = 0.0;     tyre_rr: float = 0.0
    tyre_wear_fl: float = 0.0; tyre_wear_fr: float = 0.0
    tyre_wear_rl: float = 0.0; tyre_wear_rr: float = 0.0
    dmg_front: float = 0.0;   dmg_rear: float = 0.0
    dmg_left: float = 0.0;    dmg_right: float = 0.0
    dmg_centre: float = 0.0
    last_splits: list = field(default_factory=list)
    best_splits: list = field(default_factory=list)
    spline: float = 0.0;      track_len: float = 0.0
    wx: Optional[float] = None; wz: Optional[float] = None
    vx: Optional[float] = None; vz: Optional[float] = None
    cars_data: list = field(default_factory=list)
    time_left: float = 0.0
    reloj_leido: float = 0.0     # cuándo se escribió ese time_left
    updated: float = 0.0
    # v6: estado del juego (0=OFF 1=REPLAY 2=LIVE 3=PAUSE). Default LIVE para
    # compatibilidad con el bridge, que no lo reporta.
    status: int = 2
    sector_index: int = 0
    last_sector_ms: int = 0
    in_pitlane: bool = False
    tyres_out: int = 0
    brake: float = 0.0
    slip_fl: float = 0.0; slip_fr: float = 0.0
    slip_rl: float = 0.0; slip_rr: float = 0.0

@dataclass
class LapRecord:
    lap: int; time_ms: float; fuel_used: float; pos: int = 0

@dataclass
class SpotterState:
    left: bool = False;   right: bool = False
    left_timer: float = 0.0; right_timer: float = 0.0
    # v6: debounce — inicio de racha de detección / de ausencia
    left_seen_t: float = 0.0;  right_seen_t: float = 0.0
    left_gone_t: float = 0.0;  right_gone_t: float = 0.0


_lock              = threading.Lock()
_alert_times_lock  = threading.Lock()   # protects _alert_times (can fire from multiple threads)
_convo_lock        = threading.Lock()   # protects _convo read-modify-write

_current      = Telemetry()
_lap_history: deque[LapRecord] = deque(maxlen=15)


def _is_live(t: Telemetry) -> bool:
    """True solo cuando AC está en pista (LIVE) — sin alertas en menú/replay/pausa."""
    return t.status == 2


class _Consumo:
    """Combustible gastado en la vuelta en curso, sumando lo que baja el tanque
    de un paquete al siguiente. Así repostar a mitad de vuelta no lo falsea.

    Una vuelta que no se vio desde el principio devuelve 0: `_calc_fuel_laps`
    la descarta, y no se promete más autonomía de la que hay."""
    INICIO_MS = 5000      # hasta aquí la vuelta cuenta como vista entera
    SALTO_L   = 1.0       # una bajada mayor entre paquetes no es consumo

    def __init__(self) -> None:
        self.reiniciar()

    def reiniciar(self) -> None:
        self._vuelta   = -1
        self._previo   = 0.0
        self._gastado  = 0.0
        self._completa = False

    def actualizar(self, t: Telemetry) -> float:
        """Litros de la vuelta que se acaba de cerrar; 0 si no se cerró ninguna."""
        if self._vuelta >= 0:
            baja = self._previo - t.fuel
            if 0 < baja <= self.SALTO_L:
                self._gastado += baja
        self._previo = t.fuel
        if t.lap == self._vuelta:
            return 0.0
        cerrada = self._vuelta >= 0 and t.lap == self._vuelta + 1
        usado = self._gastado if cerrada and self._completa else 0.0
        self._vuelta   = t.lap
        self._gastado  = 0.0
        self._completa = cerrada or t.lap_time_ms < self.INICIO_MS
        return usado


_consumo = _Consumo()


def _calc_fuel_laps(fuel: float) -> float:
    """Vueltas de combustible restantes según el consumo real de las últimas
    vueltas. La fuente SHM no trae fuel_laps; las vueltas de pits (consumo ~0)
    se descartan para no inflar la estimación."""
    if fuel <= 0:
        return 0.0
    usages = [r.fuel_used for r in list(_lap_history)[-4:] if r.fuel_used > 0.05]
    usages = usages[-3:]
    if not usages:
        return 0.0
    return fuel / (sum(usages) / len(usages))


# ── Splits desde transiciones de sector (fuente SHM) ─────────────────────────
# AC reporta currentSectorIndex + lastSectorTime; los arrays de splits solo
# existían en el bridge. Acumulamos: al pasar de sector k→k+1 (o cerrar vuelta)
# lastSectorTime es el tiempo del sector recién completado.
_SECTOR_COUNT = 3
_sector_lock = threading.Lock()
_sector_seen = -1               # último sector_index observado
_sector_acc: dict[int, int] = {}  # sector → ms de la vuelta en curso
_last_splits_v6: list = []      # splits de la última vuelta cerrada
_best_splits_v6: list = []      # mejores sectores (vuelta ideal, min por sector)


def _reset_sector_state(conservar_mejores: bool = False) -> None:
    """Olvida la vuelta en curso. Los mejores sectores solo valen para la misma
    pista y el mismo coche."""
    global _sector_seen, _sector_acc, _last_splits_v6, _best_splits_v6
    with _sector_lock:
        _sector_seen = -1
        _sector_acc = {}
        _last_splits_v6 = []
        if not conservar_mejores:
            _best_splits_v6 = []


def _last_lap_splits() -> list:
    with _sector_lock:
        return list(_last_splits_v6)


def _best_sector_splits() -> list:
    with _sector_lock:
        return list(_best_splits_v6)


def _ingest_sector(sector_index: int, last_sector_ms: int, lap: int) -> None:
    global _sector_seen, _sector_acc, _last_splits_v6, _best_splits_v6
    with _sector_lock:
        if sector_index == _sector_seen:
            return
        prev = _sector_seen
        _sector_seen = sector_index
        if prev < 0:
            return  # primer paquete: no sabemos qué sector se completó
        completed = prev
        expected_next = (prev + 1) % _SECTOR_COUNT
        if sector_index != expected_next:
            # Salto de sectores (pits, teleport, telemetría perdida): vuelta rota
            _sector_acc = {}
            return
        if last_sector_ms > 0:
            _sector_acc[completed] = last_sector_ms
        if sector_index == 0:
            # Vuelta cerrada: solo cuenta si tenemos TODOS los sectores
            if len(_sector_acc) == _SECTOR_COUNT:
                _last_splits_v6 = [_sector_acc[i] for i in range(_SECTOR_COUNT)]
                if len(_best_splits_v6) == _SECTOR_COUNT:
                    _best_splits_v6 = [min(_best_splits_v6[i], _last_splits_v6[i])
                                       for i in range(_SECTOR_COUNT)]
                else:
                    _best_splits_v6 = list(_last_splits_v6)
            _sector_acc = {}
_convo:        deque[dict]     = deque(maxlen=12)
_alert_times:  dict[str,float] = {}
_spotter       = SpotterState()

_tts_pq:   queue.PriorityQueue[tuple[int, Optional[str]]] = queue.PriorityQueue()
_voice_q:  queue.Queue[str]  = queue.Queue()

_connected        = False
_tts_busy         = threading.Event()
_tts_finished_at: float = time.time()  # start in "just finished" state so suppress check works
_last_message     = ""
_muted            = False
_gap_mode         = False
_voice_lock       = threading.Lock()   # one LLM call at a time — prevents response flood
_race_started     = False      # True after lap 1 starts
_pre_race_done    = False      # True after pre-race briefing has been given
_race_finished    = False      # True after debrief has fired
_reloj_visto      = False      # en esta carrera el reloj ha corrido (es por tiempo)
_last_session     = -1         # previous session type; used to detect session changes
_vuelta_viva      = -1         # vueltas en el último paquete en pista (ver reinicio)
_car_db: dict[str, dict] = {} # built at startup from AC's ui_car.json files

# Crash & dirty move detection
_prev_dmg_max     = 0.0        # max damage value from last frame (compat)
_prev_dmg_parts   = (0.0, 0.0, 0.0, 0.0, 0.0)  # frente, atrás, izq, der, centro
_prev_position    = -1         # race position last frame (to detect sudden pos loss)
_was_off_track    = False      # flanco: solo avisar al SALIR de pista, no mientras sigue afuera
_on_track_since   = 0.0        # timestamp: cuándo volvió a pista (histéresis anti-flicker)
_OFF_TRACK_REARM_S = 0.5       # tiempo continuo en pista antes de poder re-disparar

# Contadores de patrones de manejo de LA SESIÓN ACTUAL — se acumulan mientras
# corre la sesión y se vuelcan a victor_memory.record_session_patterns() al
# cambiar de sesión (ver _file_worker), después se resetean a 0.
_session_off_track_count = 0
_session_lockup_count    = 0
_session_crash_count     = 0

# Driver name registry: race_pos (int) → {name, first_name, car}
_drivers: dict[int, dict] = {}
_drivers_lock = threading.Lock()

# Mini-sector zone coaching
_zone_lock       = threading.Lock()
_zone_current    = -1          # zone index currently being traversed
_zone_entry_t    = 0.0         # wall-clock when current zone started
_zone_cur_lap: list[Optional[float]]  = [None] * _N_ZONES  # times this lap per zone
_zone_best:    list[Optional[float]]  = [None] * _N_ZONES  # personal best per zone
_zone_last:    list[Optional[float]]  = [None] * _N_ZONES  # last completed lap per zone
_last_zone_deltas: list[tuple[float, int]] = []             # (delta_s, zone_idx) worst zones last lap

# Gap trend history: {car_idx: deque of last 5 gap measurements at lap boundaries}
_gap_snapshots:   dict[int, deque] = defaultdict(lambda: deque(maxlen=5))
_gap_snaps_lock   = threading.Lock()

# Deferred messages (non-critical TTS queued during braking zones).
# Vencen a los _DEFERRED_STALE_S: sin esto, un mensaje de "bajaste tiempo" o
# similar podía quedar pospuesto hasta la próxima vez que el piloto estuviera
# fuera de TODAS las zonas de frenada mapeadas de la pista — que tras un
# trompo/salida de pista (donde se entra y sale de zonas de frenada
# seguido mientras se recupera) podía ser mucho después del evento que lo
# disparó, y llegaba desconectado de contexto (reportado en vivo: "nunca
# escuché que dijera eso").
_DEFERRED_STALE_S = 25.0
# Lo que preguntó el piloto no vence; pasado esto, le basta con no estar en curva.
_PEDIDA_ESPERA_S = 15.0
_deferred_msgs:   list[tuple[int, str, float, float]] = []   # (priority, text, queued_at, ttl)
_deferred_lock    = threading.Lock()

# Radio: lo ya dicho y el nivel de charla que pidió el piloto.
_memoria        = radio.Memoria()
_nivel_radio    = cfg.RADIO_LEVEL
_ultimo_detalle = ""                 # lo que se dice si pide "más detalle"
_pos_dicha      = 0                  # posición en la última vuelta
_deltas_previos: Optional[list] = None
_pilot_talking  = threading.Event()  # mientras habla, lo no urgente espera


def _reset_radio() -> None:
    """Sesión nueva: nada de lo dicho ni de los gaps anteriores cuenta."""
    global _ultimo_detalle, _pos_dicha, _deltas_previos
    _memoria.reset()
    _ultimo_detalle = ""
    _pos_dicha = 0
    _deltas_previos = None
    with _gap_snaps_lock:
        _gap_snapshots.clear()


# ─── LLM ────────────────────────────────────────────────────────────────────────

_SYSTEM = """\
Eres Victor, ingeniero de carrera de Julián, por radio en Assetto Corsa.
El piloto va conduciendo: cada palabra le cuesta atención.

CÓMO HABLAS
- Primero la orden o la respuesta; el motivo después, solo si cabe. Una idea.
- Máximo catorce palabras. Sin listas y sin recitar telemetría.
- UNA sola instrucción, en frase normal: nunca varias órdenes separadas por comas.
- Español de España y de boxes: «boxes», no «pit».
- Contesta exactamente lo que pregunta. Más detalle solo si lo pide.
- Si no cambia lo que él haría, no lo digas. Ni consejos genéricos ni ánimos de relleno.
- NUNCA INVENTES DATOS ni hagas cuentas: usa las conclusiones del contexto tal como vienen.
  Si el dato falta o no es fiable, dilo en pocas palabras: "No tengo ese dato."
- El nombre Julián, casi nunca: solo en una emergencia o un récord.
- Emoción breve solo en un choque o un récord.
- Texto plano, sin markdown ni emojis. Posición: "segundo", nunca "P2".

EJEMPLOS
¿Llego? Sí, alcanza. Te sobran dos vueltas.
¿Entro ya? No. Aguanta fuera.
¿Qué hago? Box en esta vuelta: no llegas.
¿Cómo voy? Cuarto. El de delante a ocho décimas.
"""

if CONTROLLER_MODE:
    _SYSTEM += (
        "\n\nCONTROLLER MODE ACTIVO: El piloto usa MANDO (stick analógico), no volante. "
        "Adapta TODOS los consejos de conducción a esta limitación:\n"
        "- Énfasis en suavidad y progresividad de inputs (no precisión quirúrgica de volante).\n"
        "- En frenada: 'frena progresivo y temprano' mejor que 'frena tardío al límite'.\n"
        "- En aceleración: 'sal suave para no perder tracción' no 'modula el volante'.\n"
        "- Evita referencias a técnicas de volante (contrarremolque fino, corrección rápida).\n"
        "- El stick tiene menos resolución: preferir estabilidad sobre el límite extremo."
    )


def _get_driver_name(race_pos: int, fallback: str = "") -> str:
    """Return first name of driver at race_pos, or fallback string."""
    with _drivers_lock:
        d = _drivers.get(race_pos)
    if d:
        return d.get("first_name") or d.get("name", fallback) or fallback
    return fallback


def _zone_label_for(track: str, zone_idx: int) -> str:
    """Map a zone index (0 to _N_ZONES-1) to a track location label."""
    zone_start = zone_idx / _N_ZONES
    zone_end   = (zone_idx + 1) / _N_ZONES
    zone_mid   = (zone_start + zone_end) / 2
    hints = ZONE_HINTS.get(track) or ZONE_HINTS.get(track.replace("ks_", ""), [])
    for (h_start, h_end, label) in hints:
        if h_start <= zone_mid <= h_end:
            return label
    return f"zona del {int(zone_start*100)}-{int(zone_end*100)}% del circuito"


def _ref_lap_ms(t: Telemetry) -> float:
    return _mejor_valida(t.best_lap_ms) or _mejor_valida(t.last_lap_ms)


def _restante_ms(t: Telemetry, ahora: float) -> float:
    """El reloj llega una vez por segundo: se le descuenta lo que lleva escrito."""
    if t.time_left > 0 and t.reloj_leido:
        return t.time_left - max(0.0, ahora - t.reloj_leido) * 1000.0
    return t.time_left


# ─── El final de una carrera por tiempo (puro) ──────────────────────────────

@dataclass(frozen=True)
class _Final:
    """El reloj a cero no es la meta: la bandera cae cuando cruza el líder."""
    vuelta: Optional[int] = None      # las suyas, la última vez
    lider_al_cero: Optional[int] = None
    lider_en_meta: bool = False       # el líder ya cruzó con el reloj agotado
    en_meta: bool = False             # él también: se acabó de verdad


def _lider(t: Telemetry) -> Optional[dict]:
    """El primero, si no es él (`cars_data` no lo incluye)."""
    return next((c for c in t.cars_data if c.get("race_pos") == 1), None)


def _paso_final(antes: _Final, t: Telemetry, restante_ms: float) -> _Final:
    if t.session != 2 or restante_ms > 0:
        return _Final(vuelta=t.lap)
    lider = _lider(t)
    al_cero, en_meta_lider = antes.lider_al_cero, antes.lider_en_meta
    if lider and t.position > 1:
        if al_cero is None:
            al_cero = lider.get("lap", 0)
        en_meta_lider = en_meta_lider or lider.get("lap", 0) > al_cero
    cruce = antes.vuelta is not None and t.lap == antes.vuelta + 1
    return _Final(vuelta=t.lap, lider_al_cero=al_cero, lider_en_meta=en_meta_lider,
                  en_meta=antes.en_meta or (cruce and (t.position <= 1 or en_meta_lider)))


_final = _Final()


def _vigilar_final(t: Telemetry, ahora: float) -> None:
    global _final
    if _is_live(t) and _reloj_visto:
        _final = _paso_final(_final, t, _restante_ms(t, ahora))


def _faltan_vueltas(t: Telemetry) -> Optional[int]:
    # Por debajo de -1 solo puede ser un reloj agotado (-1 es «sin límite»).
    lider = _lider(t)
    return radio.vueltas_restantes(t.session, t.time_left, _ref_lap_ms(t),
                                   t.spline if 0.0 < t.spline < 1.0 else 0.0,
                                   por_tiempo=_reloj_visto or t.time_left < -1,
                                   lider=lider.get("spline") if lider else None,
                                   lider_en_meta=_final.lider_en_meta,
                                   primero=t.position <= 1)


def _rival_en(t: Telemetry, pos: int, delante: bool, al_cruzar: bool) -> Optional["radio.Rival"]:
    """Rival en la posición `pos`. Al cruzar meta se comparan las dos últimas
    fotos de gap (la última se acaba de tomar); a media vuelta, ahora vs la última."""
    car = next((c for c in t.cars_data if c.get("race_pos", 99) == pos), None)
    if car is None:
        return None
    gap = _gap_seconds(t, car)
    if gap >= 99:
        return None
    with _gap_snaps_lock:
        hist = list(_gap_snapshots.get(car.get("idx", -1), []))
    if al_cruzar:
        cambio = hist[-1] - hist[-2] if len(hist) >= 2 else None
    else:
        cambio = gap - hist[-1] if hist else None
    nombre = (car.get("driver_name") or _get_driver_name(pos, "")).split()
    return radio.Rival(nombre[0] if nombre else "", gap, cambio, delante)


def _rivales(t: Telemetry, al_cruzar: bool = False):
    if t.position <= 0:
        return None, None
    return (_rival_en(t, t.position - 1, True, al_cruzar),
            _rival_en(t, t.position + 1, False, al_cruzar))


def _situacion(t: Telemetry) -> str:
    delante = detras = None
    for car in t.cars_data:
        if car.get("in_pit") or car.get("in_pitlane"):
            continue
        diff = (car.get("spline", t.spline) - t.spline + 0.5) % 1.0 - 0.5
        gap = _gap_seconds(t, car)
        if diff >= 0:
            delante = gap if delante is None else min(delante, gap)
        else:
            detras = gap if detras is None else min(detras, gap)
    carrera = t.session == 2
    r_del, r_det = _rivales(t) if carrera else (None, None)
    ref = _ref_lap_ms(t)
    return radio.situacion(
        rival_delante=r_del.gap if r_del else None, rival_detras=r_det.gap if r_det else None,
        trafico_delante=delante, trafico_detras=detras,
        primera_vuelta=carrera and t.lap == 0,
        final=carrera and ref > 30000 and 0 < t.time_left < 1.5 * ref,
    )


def _pasa(t: Telemetry):
    """Filtro de charla para este momento: importancia -> ¿se dice?"""
    sit, nivel = _situacion(t), _nivel_radio
    return lambda importancia: radio.permitido(importancia, sit, nivel)


def _foto(t: Telemetry) -> "radio.Foto":
    with _lock:
        usos = [r.fuel_used for r in _lap_history if r.fuel_used > 0.05][-3:]
    delante, detras = _rivales(t)
    splits_ok = len(t.last_splits) == len(t.best_splits) == 3
    return radio.Foto(
        posicion=t.position, coches=t.cars, sesion=t.session, delante=delante, detras=detras,
        litros=t.fuel, vueltas_comb=t.fuel_laps,
        consumo=sum(usos) / len(usos) if usos else 0.0, restantes=_faltan_vueltas(t),
        temps=(t.tyre_fl, t.tyre_fr, t.tyre_rl, t.tyre_rr), rango=_parse_tyre_range(t.car),
        desgaste=min(t.tyre_wear_fl, t.tyre_wear_fr, t.tyre_wear_rl, t.tyre_wear_rr),
        danos=(t.dmg_front, t.dmg_rear, t.dmg_left, t.dmg_right, t.dmg_centre),
        deltas=[t.last_splits[i] - t.best_splits[i] for i in range(3)] if splits_ok else None,
    )


def _ctx() -> str:
    """Contexto para el LLM: lo ya concluido, no una lista de cifras."""
    with _lock:
        t = _current
    donde = f"{t.track}{('/' + t.track_layout) if t.track_layout else ''}"
    coche = CAR_PROFILES.get(_classify_car(t.car) if t.car else "", {}).get("label", "")
    cabeza = f"{_session_name(t.session)} en {donde}" + (f", {coche}" if coche else "") + "."
    return f"{cabeza}\n{radio.conclusiones(_foto(t))}"


def _groq(user_msg: str, max_tokens: int = 110, allow_local: bool = False) -> str:
    # BUG FIX: snapshot convo under lock to avoid race between concurrent LLM threads
    with _convo_lock:
        messages = list(_convo) + [{"role": "user", "content": user_msg}]
    reply = _brain.complete(_SYSTEM, messages, max_tokens=max_tokens, allow_local=allow_local)
    if not reply:
        print(f"[Brain] Todos los backends caídos ({_brain.status()})")
        return ""
    with _convo_lock:
        _convo.append({"role": "user", "content": user_msg})
        _convo.append({"role": "assistant", "content": reply})
    return reply

# ─── STT ─────────────────────────────────────────────────────────────────────────

def _transcribe(wav_path: str) -> str:
    return victor_brain.transcribe(wav_path)

# ─── TTS ─────────────────────────────────────────────────────────────────────────

import re as _re

_ORDINALS = {1: "primero", 2: "segundo", 3: "tercero", 4: "cuarto", 5: "quinto",
             6: "sexto", 7: "séptimo", 8: "octavo", 9: "noveno", 10: "décimo"}


def _ordinal(n: int) -> str:
    return _ORDINALS.get(n, f"puesto {n}")


def _lap_words(total_s: float, decimals: str) -> str:
    m, sec = divmod(int(total_s), 60)
    unit = "minuto" if m == 1 else "minutos"
    return f"{m} {unit} {sec} con {decimals}" if m else f"{sec} con {decimals} segundos"


def _speakable(text: str) -> str:
    """Reescribe símbolos y formatos que Piper lee mal.

    Medido con ida y vuelta Piper -> Whisper: "4° de 16" sonaba "cuatro grados
    de 16", "104°C" -> "104 grados C", "+0.32s vs tu mejor" -> "más 0.32 SVS
    tu mejor", "102.345s" -> "102.345 As". Se aplica a TODO lo que se
    sintetiza, incluidas las respuestas del LLM."""
    t = _re.sub(r"[*_`#]+", "", text)        # markdown que el LLM a veces cuela
    t = _re.sub(r"\s*[—–]\s*", ", ", t)
    t = _re.sub(r"(\d+(?:[.,]\d+)?)\s*°\s*C\b", r"\1 grados", t)
    t = _re.sub(r"\b(\d{1,2})°", lambda m: _ordinal(int(m.group(1))), t)
    t = _re.sub(r"\bP(\d{1,2})\b", lambda m: _ordinal(int(m.group(1))), t)
    # 1:42.345 -> 1 minuto 42 con 345
    t = _re.sub(r"\b(\d{1,2}):(\d{2})[.,](\d{1,3})\b",
                lambda m: _lap_words(int(m.group(1)) * 60 + int(m.group(2)), m.group(3)), t)
    # 102.345s (tiempo de vuelta en segundos) -> 1 minuto 42 con 345
    t = _re.sub(r"(?<![\d+-])(\d{2,3})[.,](\d{1,3})\s*s\b",
                lambda m: _lap_words(int(m.group(1)), m.group(2)) if int(m.group(1)) >= 60
                else f"{m.group(1)} coma {m.group(2)} segundos", t)
    # +0.32s / -1.2s -> más 0 coma 32 segundos
    t = _re.sub(r"([+-])(\d+)[.,](\d+)\s*s\b",
                lambda m: f"{'más' if m.group(1) == '+' else 'menos'} {m.group(2)} coma {m.group(3)} segundos", t)
    t = _re.sub(r"\b(\d+)[.,](\d+)\s*s\b", r"\1 coma \2 segundos", t)
    t = _re.sub(r"\b(\d+)\s*s\b", r"\1 segundos", t)
    t = _re.sub(r"(\d+(?:[.,]\d+)?)\s*L/v\b", r"\1 litros por vuelta", t)
    t = _re.sub(r"(\d+(?:[.,]\d+)?)\s*L\b", r"\1 litros", t)
    t = _re.sub(r"\s*%", " por ciento", t)
    t = _re.sub(r"\bvs\.?\b", "contra", t)
    return _re.sub(r"\s{2,}", " ", t).strip()


_piper: Optional[PiperVoice] = None

def _load_piper():
    global _piper
    try:
        _piper = PiperVoice.load(PIPER_MODEL)
        print(f"[TTS] piper: {Path(PIPER_MODEL).parent.name}")
    except Exception as e:
        print(f"[TTS] piper falló: {e}")


_TTS_MARGIN_S = 5.0    # colchón por arranque de paplay/espeak-ng y overhead del pipeline de audio
_TTS_MIN_TIMEOUT_S = 10.0
_TTS_MAX_TIMEOUT_S = 50.0  # ver _tts_timeout: techo para no bloquear indefinidamente la cola de TTS
_ESPEAK_SPEED_WPM = 158  # -s de espeak-ng — fuente única, ver _speak_espeak y _tts_timeout


def _tts_timeout(duration_s: float) -> float:
    # El timeout fijo (antes 20s) cortaba a la mitad cualquier mensaje largo
    # (un briefing típico son ~37s de audio real) y caía al fallback de
    # espeak-ng — la "voz robot" reportada. El timeout ahora sigue la
    # duración real (o estimada) del audio — pero con techo: _tts_worker es
    # una sola cola secuencial, así que un mensaje sin límite podía bloquear
    # una alerta prioridad=1 (salida de pista, bloqueo de frenos) encolada
    # detrás durante todo lo que dure el mensaje largo. 50s cubre un
    # briefing típico (~37s) con margen sin dejar la cola sin techo.
    return min(_TTS_MAX_TIMEOUT_S, max(_TTS_MIN_TIMEOUT_S, duration_s + _TTS_MARGIN_S))


def _speak_piper(text: str) -> bool:
    if _piper is None:
        return False
    tmp = None
    try:
        chunks = list(_piper.synthesize(_speakable(text)))
        if not chunks:
            return False
        sample_rate = chunks[0].sample_rate
        total_samples = sum(len(c.audio_int16_bytes) // 2 for c in chunks)
        audio_duration_s = total_samples / sample_rate
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            tmp = f.name
        with wave.open(tmp, "wb") as wf:
            wf.setnchannels(chunks[0].sample_channels)
            wf.setsampwidth(chunks[0].sample_width)
            wf.setframerate(sample_rate)
            for c in chunks:
                wf.writeframes(c.audio_int16_bytes)
        import subprocess
        subprocess.run(["paplay", tmp], capture_output=True, timeout=_tts_timeout(audio_duration_s))
        return True
    except Exception as e:
        print(f"[TTS piper] {e}")
        return False
    finally:
        # Si paplay cuelga/timeoutea, la excepción saltaba directo al except
        # y este unlink (antes después del subprocess.run) nunca corría —
        # quedaba un .wav huérfano en /tmp por cada fallo, para siempre.
        if tmp:
            Path(tmp).unlink(missing_ok=True)


def _speak_espeak(text: str):
    import subprocess
    # Mismo problema que Piper: sin estimar duración, un timeout fijo corta
    # mensajes largos a la mitad. espeak-ng no expone la duración de antemano
    # (sintetiza y reproduce en el mismo paso), así que se estima por
    # cantidad de palabras a la velocidad configurada.
    words = len(text.split())
    est_duration_s = words / (_ESPEAK_SPEED_WPM / 60.0)
    try:
        subprocess.run(["espeak-ng", "-v", "es-419", "-s", str(_ESPEAK_SPEED_WPM), "-a", "180", _speakable(text)],
                       capture_output=True, timeout=_tts_timeout(est_duration_s))
    except Exception as e:
        print(f"[TTS espeak] {e}")


def _split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    return parts or [text]


def _atender(pri: int, text: str) -> None:
    """Un mensaje de la cola: se dice, espera a la recta o se descarta."""
    global _tts_finished_at, _last_message
    # «Cállate»: pasan spotter (0), críticas (1) y lo que él pregunte.
    if _muted and pri >= 2 and not getattr(text, "pedida", False):
        _descartar(text, "en silencio")
        return
    if pri >= 1 and (not _can_talk(text) or (pri >= 2 and _pilot_talking.is_set())):
        # Se encoló en recta pero ya entramos en curva: esperar.
        _defer(pri, text)
        return
    _tts_busy.set()
    _last_message = text
    try:
        _ducker.duck()          # baja SOLO el juego mientras Victor habla
        sentences = _split_sentences(text) if pri >= 1 else [text]
        for i, sentence in enumerate(sentences):
            if i > 0 and not _can_talk(sentence):
                # Mensaje largo (briefing, debrief): el resto sigue en la recta.
                _defer(pri, _Frase(" ".join(sentences[i:]), (),
                                   getattr(text, "pedida", False),
                                   getattr(text, "desde", None)))
                break
            print(f"\n[Victor P{pri}] {sentence}")
            if not _speak_piper(sentence):
                _speak_espeak(sentence)
    finally:
        # Restaurar ya si no hay más mensajes en cola; si hay, se mantiene
        # agachado y no "bombea" el volumen entre frases seguidas.
        if _tts_pq.empty():
            _ducker.restore()
        _tts_finished_at = time.time()
        _tts_busy.clear()


def _tts_worker():
    while True:
        pri, text = _tts_pq.get()
        if text is None:
            break
        try:
            _atender(pri, text)
        finally:
            _tts_pq.task_done()


# ─── Braking zone helpers ─────────────────────────────────────────────────────────

def _in_braking_zone() -> bool:
    """True if car is currently inside a mapped braking zone for this track."""
    with _lock:
        spline = _current.spline
        track  = _current.track
        speed  = _current.speed
    if speed < 30:      # pit lane / standing start — don't suppress
        return False
    for (s, e) in BRAKING_ZONES.get(track, []):
        if s <= e:
            if s <= spline <= e:
                return True
        else:           # wrap-around: e.g. (0.96, 0.06) straddles 0/1
            if spline >= s or spline <= e:
                return True
    return False


def _in_corner() -> bool:
    """Regla del piloto: en curva solo habla el spotter. Zonas de frenada
    mapeadas, curva detectada por telemetría o tramo de curva del mapa."""
    if _in_braking_zone() or _corner.in_corner():
        return True
    with _lock:
        spline, speed = _current.spline, _current.speed
    return speed >= victor_corner.MIN_SPEED and _corner_map.is_corner(spline)


def _can_talk(text: str) -> bool:
    """¿Puede empezar ESTA frase ya? En recta Y con recta suficiente por
    delante para terminarla antes de la próxima curva."""
    if _in_corner():
        return False
    if getattr(text, "pedida", False) and time.time() - text.desde > _PEDIDA_ESPERA_S:
        return True                       # ya esperó: suena aunque la recta no dé
    with _lock:
        spline, speed, tlen = _current.spline, _current.speed, _current.track_len
    if speed < victor_corner.MIN_SPEED:
        return True                       # boxes/parrilla: sin restricción
    first = _split_sentences(text)[0] if text else ""
    need_m = speed / 3.6 * victor_corner.speech_seconds(first)
    return _corner_map.clear_ahead_m(spline, tlen) >= need_m


class _Frase(str):
    """Texto en cola que sabe qué deshacer si al final no llega a sonar y si
    lo pidió el piloto (entonces suena siempre)."""
    deshacer: tuple = ()
    pedida: bool = False
    desde: float = 0.0

    def __new__(cls, texto: str, deshacer: tuple = (), pedida: bool = False,
                desde: Optional[float] = None):
        frase = super().__new__(cls, texto)
        frase.deshacer = tuple(deshacer)
        frase.pedida = pedida
        frase.desde = time.time() if desde is None else desde
        return frase


def _fundir(a: str, b: str) -> "_Frase":
    return _Frase(a, getattr(a, "deshacer", ()) + getattr(b, "deshacer", ()),
                  getattr(a, "pedida", False) or getattr(b, "pedida", False),
                  getattr(a, "desde", None))


def _descartar(texto: str, motivo: str) -> None:
    """Un mensaje que no va a sonar: queda en el log y lo que se anotó como
    dicho se olvida, para decirlo cuando toque."""
    for deshacer in getattr(texto, "deshacer", ()):
        deshacer()
    if _can_alert(f"descartado:{texto}", 60.0):      # en silencio se repite cada 6 s
        print(f"[TTS] Mensaje descartado ({motivo}): '{texto}'")


def _defer(priority: int, text: str, ttl: Optional[float] = None) -> None:
    """Guarda el mensaje para la próxima recta. Sin duplicados: el mismo
    texto ya en espera no se encola otra vez (en Spa se repetía 7 veces).
    Lo que pidió el piloto no vence."""
    if getattr(text, "pedida", False):
        ttl = math.inf
    with _deferred_lock:
        for i, m in enumerate(_deferred_msgs):
            if m[1] == text:
                # Ya está en espera: lo que anotó este viaja con el que esperaba.
                frase = _fundir(m[1], text)
                _deferred_msgs[i] = (m[0], frase, m[2], math.inf if frase.pedida else m[3])
                return
        _deferred_msgs.append((priority, text, time.time(),
                               _DEFERRED_STALE_S if ttl is None else ttl))


def _drenar_diferidos(ahora: float) -> None:
    """Saca de la espera lo que ya cabe en la recta. Lo vencido (ver
    _DEFERRED_STALE_S) se descarta en vez de decir algo desconectado del
    momento que lo disparó."""
    vencidos = []
    with _deferred_lock:
        keep = []
        for m in _deferred_msgs:
            if ahora - m[2] > m[3]:
                vencidos.append(m[1])
            else:
                keep.append(m)
        # Uno por vez, el más urgente primero, y solo si cabe en la
        # recta que queda por delante.
        keep.sort(key=lambda m: (m[0], m[2]))
        if (keep and not (keep[0][0] >= 2 and _pilot_talking.is_set())
                and _can_talk(keep[0][1])):
            pri, txt = keep[0][0], keep[0][1]
            keep = keep[1:]
            _tts_pq.put((pri, txt))
        _deferred_msgs[:] = keep
    for texto in vencidos:
        _descartar(texto, "venció")


def _parse_tyre_range(car_id: str) -> tuple[float, float]:
    """Return (optimal_lo, optimal_hi) in °C for the current car type."""
    car_type = _classify_car(car_id) if (car_id and _car_db) else "street"
    trange   = CAR_PROFILES.get(car_type, CAR_PROFILES["street"]).get("tyre_range", "70-95")
    try:
        lo, hi = trange.replace("°C", "").split("-")
        return float(lo), float(hi)
    except Exception:
        return 70.0, 95.0


def _say(text: str, priority: int = 2, ttl: Optional[float] = None,
         al_descartar: Optional[Callable[[], None]] = None, pedida: bool = False):
    """Priority 0=spotter, 1=critical, 2=normal.
    Regla del piloto: en curva SOLO habla el spotter (0); todo lo demás,
    incluidas las críticas, espera a la recta (se dice al salir)."""
    if not text or not text.strip():
        return
    text = _Frase(text.strip(), (al_descartar,) if al_descartar else (), pedida)
    if priority >= 1 and (not _can_talk(text) or (priority >= 2 and _pilot_talking.is_set())):
        _defer(priority, text, ttl)
        return
    _tts_pq.put((priority, text))

# ─── SPOTTER ─────────────────────────────────────────────────────────────────────

def _side_of(our_x: float, our_z: float, our_vx: float, our_vz: float,
              other_x: float, other_z: float) -> str:
    spd = math.sqrt(our_vx**2 + our_vz**2)
    if spd < 0.5:
        return "right"
    fwd_x, fwd_z  = our_vx / spd, our_vz / spd
    right_x, right_z = _right_of(fwd_x, fwd_z)
    dx, dz = other_x - our_x, other_z - our_z
    return "right" if (dx * right_x + dz * right_z) > 0 else "left"


def _right_of(fwd_x: float, fwd_z: float) -> tuple[float, float]:
    """Vector 'a mi derecha' en el plano XZ del MUNDO de Assetto Corsa.

    Vista cenital real de AC = X a la derecha y Z hacia ABAJO (verificado con
    la línea de IA de Spa: en (x, z) su área sale positiva/antihoraria, y Spa
    se corre en sentido horario). Con Z hacia abajo, girar el avance 90° en
    horario da (-fz, fx). La fórmula anterior (fz, -fx) cantaba el lado al revés.
    """
    return -fwd_z, fwd_x


def _reset_spotter():
    """Clear spotter state — call on UDP disconnect or session reset."""
    global _spotter
    if _spotter.left or _spotter.right:
        _say("Despejado.", priority=0)
    _spotter = SpotterState()


def _run_spotter(t: Telemetry):
    # Sin rivales visibles TODAVÍA hay trabajo si el spotter está activo:
    # el estado debe poder despejarse (el rival pudo salir de cars_data).
    if not t.cars_data and not (_spotter.left or _spotter.right):
        return

    our_x  = t.wx or 0.0;  our_z  = t.wz or 0.0
    our_vx = t.vx or 0.0;  our_vz = t.vz or 0.0
    spd_v  = math.sqrt(our_vx ** 2 + our_vz ** 2)
    have_coords = (t.wx is not None and t.vx is not None and spd_v > 0.5)

    detect_left = detect_right = False
    now = time.time()

    for car in t.cars_data:
        c_spline = car.get("spline", 0.0)
        c_speed  = car.get("speed", 0.0) / 3.6
        c_lap    = car.get("lap", 0)

        diff = t.spline - c_spline
        if diff > 0.5:    diff -= 1.0
        elif diff < -0.5: diff += 1.0

        avg_spd = (t.speed / 3.6 + c_speed) / 2
        if avg_spd < 5 or t.track_len < 100:
            continue
        gap_s = abs(diff) * t.track_len / avg_spd

        # ── Blue flag: they are a LAP AHEAD and approaching from behind ──
        if c_lap > t.lap and diff > 0 and gap_s < 4.0 and _can_alert("blue_flag"):
            nombre = (car.get("driver_name") or "").split()
            a_quien = f"a {nombre[0]}" if nombre else "al líder"
            _say(f"Bandera azul — cede {a_quien}, viene por detrás.", priority=1)

        # ── Overlap métrico (CrewChief-style) ────────────────────────────
        cx = car.get("wx");  cz = car.get("wz")
        if have_coords and cx is not None and cz is not None:
            dx, dz = cx - our_x, cz - our_z
            if math.hypot(dx, dz) > SPOTTER_ZONE_M:
                continue
            fwd_x, fwd_z = our_vx / spd_v, our_vz / spd_v
            lon = dx * fwd_x + dz * fwd_z            # + = delante
            r_x, r_z = _right_of(fwd_x, fwd_z)
            lat = dx * r_x + dz * r_z                # + = derecha
            if not (-(SPOTTER_CAR_LEN_M + SPOTTER_BEHIND_EXTRA_M) < lon < SPOTTER_CAR_LEN_M):
                continue
            if abs(lat) > SPOTTER_LAT_MAX_M:
                continue
            if lat > 0: detect_right = True
            else:       detect_left  = True
        # Sin coordenadas/rumbo NO se adivina el lado: el spline solo dice
        # delante/detrás, y cantar "izquierda" al azar es peor que callar.

    # ── State machine con debounce — sin LLM, latencia mínima ────────────
    s = _spotter
    ann_left = ann_right = clr_left = clr_right = False

    if detect_left:
        s.left_gone_t = 0.0
        if not s.left:
            if s.left_seen_t == 0.0:
                s.left_seen_t = now
            elif now - s.left_seen_t >= SPOTTER_CONFIRM_S:
                ann_left = True
    else:
        s.left_seen_t = 0.0
        if s.left:
            if s.left_gone_t == 0.0:
                s.left_gone_t = now
            elif now - s.left_gone_t >= SPOTTER_CLEAR_S:
                clr_left = True

    if detect_right:
        s.right_gone_t = 0.0
        if not s.right:
            if s.right_seen_t == 0.0:
                s.right_seen_t = now
            elif now - s.right_seen_t >= SPOTTER_CONFIRM_S:
                ann_right = True
    else:
        s.right_seen_t = 0.0
        if s.right:
            if s.right_gone_t == 0.0:
                s.right_gone_t = now
            elif now - s.right_gone_t >= SPOTTER_CLEAR_S:
                clr_right = True

    if ann_left and ann_right:
        s.left = s.right = True
        s.left_seen_t = s.right_seen_t = 0.0
        s.left_timer = s.right_timer = now
        _say("¡Cuidado, coches a ambos lados!", priority=0)
    elif ann_left:
        s.left = True;  s.left_seen_t = 0.0;  s.left_timer = now
        _say("¡Tres en paralelo, coche izquierda!" if s.right else "Coche izquierda.", priority=0)
    elif ann_right:
        s.right = True;  s.right_seen_t = 0.0;  s.right_timer = now
        _say("¡Tres en paralelo, coche derecha!" if s.left else "Coche derecha.", priority=0)

    if clr_left:
        s.left = False;  s.left_gone_t = 0.0
        _say("Despejado izquierda." if s.right else "Despejado.", priority=0)
    if clr_right:
        s.right = False;  s.right_gone_t = 0.0
        _say("Despejado derecha." if s.left else "Despejado.", priority=0)

    # "Sigue ahí" periódico mientras el overlap continúe
    if s.left and detect_left and now - s.left_timer >= SPOTTER_STILL_SECS:
        s.left_timer = now
        _say("Sigue ahí izquierda.", priority=0)
    if s.right and detect_right and now - s.right_timer >= SPOTTER_STILL_SECS:
        s.right_timer = now
        _say("Sigue ahí derecha.", priority=0)

# ─── File-based telemetry receiver ───────────────────────────────────────────────

_NONFINITE_RE = _re.compile(r'(?<=:)\s*(-?inf(?:inity)?|nan)\b', _re.IGNORECASE)


def _read_json_file(path: str) -> Optional[dict]:
    """Lee un JSON de telemetría. Tolera inf/nan crudos (printf de C): en
    carreras por vueltas el lector viejo escribía "time_left":inf y el JSON
    entero se descartaba — Victor perdía pista, coche y sesión."""
    try:
        with open(path, "r") as f:
            raw = f.read()
        try:
            return json.loads(raw)
        except ValueError:
            return json.loads(_NONFINITE_RE.sub("-1", raw))
    except Exception:
        return None


def _finalize_zone_lap() -> list[tuple[float, int]]:
    """Called at lap completion. Returns list of (delta_s, zone_idx) sorted worst-first."""
    global _zone_best, _zone_last, _zone_cur_lap, _last_zone_deltas
    deltas: list[tuple[float, int]] = []
    with _zone_lock:
        for i in range(_N_ZONES):
            cur = _zone_cur_lap[i]
            if cur is None:
                continue
            _zone_last[i] = cur
            best = _zone_best[i]
            if best is None or cur < best:
                _zone_best[i] = cur
                best = cur
            if best and cur and best > 0.1:
                d = cur - best
                if d > 0.01:          # only report meaningful losses (>10ms)
                    deltas.append((d, i))
            _zone_cur_lap[i] = None   # reset for next lap
    deltas.sort(reverse=True)
    _last_zone_deltas = deltas[:3]
    return deltas


def _reset_zone_state():
    global _zone_current, _zone_entry_t, _zone_cur_lap, _zone_best, _zone_last, _last_zone_deltas
    with _zone_lock:
        _zone_current = -1
        _zone_entry_t = 0.0
        _zone_cur_lap  = [None] * _N_ZONES
        _zone_best     = [None] * _N_ZONES
        _zone_last     = [None] * _N_ZONES
        _last_zone_deltas = []


def _tanda_nueva(motivo: str, pista: str, coche: str, vueltas: int,
                 conservar_sectores: bool) -> None:
    """Termina una tanda (otra sesión, otra pista o coche, o salida repetida):
    guarda sus patrones de manejo y olvida todo lo que no vale para la siguiente.
    `pista`, `coche` y `vueltas` son los de la tanda que TERMINA."""
    global _race_started, _race_finished, _reloj_visto, _vuelta_viva, _prev_best_lap_ms, \
           _was_off_track, _on_track_since, _prev_dmg_max, _prev_dmg_parts, _prev_position, \
           _session_off_track_count, _session_lockup_count, _session_crash_count, _final
    # A diferencia de record_debrief (solo al final de una carrera), esto corre
    # al terminar CUALQUIER tanda, así que práctica y hotlap también aportan.
    if pista and coche:
        victor_memory.record_session_patterns(
            pista, coche, laps=vueltas,
            off_track_count=_session_off_track_count,
            brake_lockup_count=_session_lockup_count,
            crash_count=_session_crash_count,
        )
    _session_off_track_count = 0
    _session_lockup_count    = 0
    _session_crash_count     = 0
    _race_started     = False
    _race_finished    = False
    _reloj_visto      = False
    _vuelta_viva      = -1
    _prev_best_lap_ms = 0.0
    _final            = _Final()
    _lap_history.clear()
    _consumo.reiniciar()
    _reset_zone_state()
    _reset_sector_state(conservar_mejores=conservar_sectores)
    _reset_radio()
    with _deferred_lock:      # nada de la tanda anterior
        _deferred_msgs.clear()
    with _alert_times_lock:
        _alert_times.clear()
    # Sin esto, un flag de excursión/daño/posición de la tanda ANTERIOR
    # sobrevivía al cambio — ej. terminar fuera de pista dejaba
    # _was_off_track=True, y si la siguiente arrancaba también fuera
    # (reinicio en el mismo lugar), esa excursión real quedaba sin avisar.
    _was_off_track  = False
    _on_track_since = 0.0
    _prev_dmg_max   = 0.0
    _prev_dmg_parts = (0.0, 0.0, 0.0, 0.0, 0.0)
    _prev_position  = -1
    print(f"[Telem] {motivo} — estado reiniciado.")


def _vigilar_reinicio(t: Telemetry) -> None:
    """Las vueltas completadas solo suben: si bajan en pista, es otra salida
    (AC reinicia sin cambiar de sesión). Un reinicio antes de cerrar la primera
    vuelta no se distingue."""
    global _vuelta_viva
    if not _is_live(t):
        return
    if t.lap < _vuelta_viva:
        _tanda_nueva("Salida repetida", t.track, t.car, _vuelta_viva,
                     conservar_sectores=True)
    _vuelta_viva = t.lap


def _ingerir_lento(p: dict, escrito: Optional[float] = None) -> None:
    """Paquete lento (~1 Hz): pista, coche, sesión, reloj y nombres."""
    global _pre_race_done, _last_session, _reloj_visto
    with _lock:
        # Capturados ANTES de sobreescribir con el nuevo track/car
        # de abajo — si no, para cuando se detecta el cambio de
        # sesión más adelante, _current.track/car ya son los de
        # la sesión NUEVA y record_session_patterns guardaría los
        # patrones de la sesión que termina bajo la llave (pista,
        # coche) equivocada.
        ending_track = _current.track
        ending_car   = _current.car
        ending_laps  = _current.lap
        antes = (_current.track, _current.track_layout, _current.car)
        new_session = p.get("session", _current.session)
        _current.session   = new_session
        if "time_left" in p:
            _current.time_left   = p["time_left"]
            _current.reloj_leido = escrito or time.time()
        if p.get("track"):
            _current.track        = p["track"]
            _current.track_layout = p.get("track_layout", "")
            _current.car          = p.get("car", _current.car)
        otra_combinacion = bool(ending_track) and antes != (
            _current.track, _current.track_layout, _current.car)

    raw_drivers = p.get("all_drivers", {})
    if raw_drivers:
        with _drivers_lock:
            _drivers.clear()
            for pos_str, info in raw_drivers.items():
                race_pos = info.get("pos", -1)
                name = (info.get("name") or "").strip()
                if name and race_pos >= 0:
                    first = name.split()[0].title() if name else ""
                    _drivers[race_pos] = {
                        "name": name, "first_name": first,
                        "car": info.get("car", ""),
                    }

    if otra_combinacion or (new_session != _last_session and new_session >= 0):
        _tanda_nueva(f"Nueva sesión: {_session_name(new_session)}",
                     ending_track, ending_car, ending_laps,
                     conservar_sectores=not otra_combinacion)
        _pre_race_done = False    # al repetir salida no; aquí toca briefing
    _last_session = new_session
    if new_session == 2 and 0 < _current.time_left < 100_000_000:
        _reloj_visto = True


def _registrar_vuelta(vuelta_previa: int, t: Telemetry, fuel_used: float) -> bool:
    """Guarda la vuelta recién cerrada y la foto de gaps a los rivales cercanos.
    `t.lap` son las completadas: ese es el número de la que se acaba de cerrar."""
    if t.lap != vuelta_previa + 1 or t.last_lap_ms <= 30000:
        return False
    _lap_history.append(LapRecord(lap=t.lap, time_ms=t.last_lap_ms,
                                  fuel_used=fuel_used, pos=t.position))
    with _gap_snaps_lock:
        for car in t.cars_data:
            idx = car.get("idx", -1)
            if idx >= 0:
                g = _gap_seconds(t, car)
                if g < 25.0:
                    _gap_snapshots[idx].append(g)
    return True


def _file_worker():
    global _connected, _current, _race_started, _zone_current, _zone_entry_t

    # Auto-detect source: SHM reader (/tmp/) preferred, bridge (ACEngineer dir) as fallback
    shm_seen = [0.0]

    def _pick_source():
        # El lector bajo wine reemplaza el JSON con unlink+rename: hay un
        # instante sin archivo. Antes eso cambiaba a Bridge, de vuelta a SHM,
        # y cada salto disparaba "Nueva sesión" + otro briefing. Se mantiene
        # SHM mientras haya existido hace menos de 10 s.
        if os.path.exists(TELEM_FAST_SHM):
            shm_seen[0] = time.time()
            return TELEM_FAST_SHM, TELEM_SLOW_SHM, "SHM"
        if time.time() - shm_seen[0] < 10.0:
            return TELEM_FAST_SHM, TELEM_SLOW_SHM, "SHM"
        if os.path.exists(TELEM_FAST_BRIDGE):
            return TELEM_FAST_BRIDGE, TELEM_SLOW_BRIDGE, "Bridge"
        return TELEM_FAST_SHM, TELEM_SLOW_SHM, "esperando"

    fast_path, slow_path, src_name = _pick_source()
    print(f"[Telem] Fuente inicial: {src_name} → {fast_path}")
    was_connected  = False
    last_fast_mtime = 0.0
    last_slow_mtime = 0.0
    last_fast_check = 0.0
    last_slow_check = 0.0
    last_source_check = 0.0
    TIMEOUT_SECS    = 3.0   # declare disconnected if no new fast file for this long

    while True:
        now_t = time.time()

        # Re-check source every 5 s (allows switching to SHM reader if it starts later)
        if now_t - last_source_check >= 5.0:
            last_source_check = now_t
            new_fast, new_slow, new_src = _pick_source()
            if new_fast != fast_path:
                fast_path, slow_path, src_name = new_fast, new_slow, new_src
                last_fast_mtime = 0.0
                last_slow_mtime = 0.0
                print(f"[Telem] Cambiando fuente → {src_name}: {fast_path}")

        # ── Slow packet (~1 Hz) ──────────────────────────────────────────
        if now_t - last_slow_check >= 0.5:
            last_slow_check = now_t
            try:
                mtime = os.path.getmtime(slow_path)
                if mtime > last_slow_mtime:
                    last_slow_mtime = mtime
                    p = _read_json_file(slow_path)
                    if p and p.get("t") == "slow":
                        _ingerir_lento(p, mtime)
            except Exception:
                pass

        # ── Fast packet (~10 Hz) ─────────────────────────────────────────
        if now_t - last_fast_check >= 0.08:
            last_fast_check = now_t
            try:
                mtime = os.path.getmtime(fast_path)
                if mtime > last_fast_mtime:
                    last_fast_mtime = mtime
                    p = _read_json_file(fast_path)
                    if p and p.get("t") == "fast":
                        _connected = True
                        if not was_connected:
                            print(f"[Telem] AC conectado via {src_name}.")
                        was_connected = True

                        with _lock:
                            prev_lap  = _current.lap

                            _current = Telemetry(
                                speed=p.get("speed", 0.0),   rpm=p.get("rpm", 0.0),
                                gear=p.get("gear", 0),        fuel=p.get("fuel", 0.0),
                                fuel_laps=p.get("fuel_laps", 0.0) or _calc_fuel_laps(p.get("fuel", 0.0)),
                                status=p.get("status", 2),
                                sector_index=p.get("sector_index", 0),
                                last_sector_ms=p.get("last_sector_ms", 0),
                                in_pitlane=bool(p.get("in_pitlane", False)),
                                lap=p.get("lap", 0),
                                lap_time_ms=p.get("lap_time_ms", 0.0),
                                best_lap_ms=p.get("best_lap_ms", 0.0),
                                last_lap_ms=p.get("last_lap_ms", 0.0),
                                position=p.get("position", 0), cars=p.get("cars", 1),
                                track=_current.track, track_layout=_current.track_layout,
                                car=_current.car,     session=_current.session,
                                tyre_compound=p.get("tyre_compound", ""),
                                tyre_fl=p.get("tyre_fl", 0.0),     tyre_fr=p.get("tyre_fr", 0.0),
                                tyre_rl=p.get("tyre_rl", 0.0),     tyre_rr=p.get("tyre_rr", 0.0),
                                tyre_wear_fl=p.get("tyre_wear_fl", 0.0),
                                tyre_wear_fr=p.get("tyre_wear_fr", 0.0),
                                tyre_wear_rl=p.get("tyre_wear_rl", 0.0),
                                tyre_wear_rr=p.get("tyre_wear_rr", 0.0),
                                dmg_front=p.get("dmg_front", 0.0),   dmg_rear=p.get("dmg_rear", 0.0),
                                dmg_left=p.get("dmg_left", 0.0),     dmg_right=p.get("dmg_right", 0.0),
                                dmg_centre=p.get("dmg_centre", 0.0),
                                last_splits=p.get("last_splits") or _last_lap_splits(),
                                best_splits=p.get("best_splits") or _best_sector_splits(),
                                spline=p.get("spline", 0.0),
                                track_len=p.get("track_len", _current.track_len),
                                wx=p.get("wx"), wz=p.get("wz"),
                                vx=p.get("vx"), vz=p.get("vz"),
                                cars_data=p.get("cars_data", []),
                                time_left=_current.time_left,
                                reloj_leido=_current.reloj_leido,
                                updated=time.time(),
                                tyres_out=p.get("tyres_out", 0),
                                brake=p.get("brake", 0.0),
                                slip_fl=p.get("slip_fl", 0.0), slip_fr=p.get("slip_fr", 0.0),
                                slip_rl=p.get("slip_rl", 0.0), slip_rr=p.get("slip_rr", 0.0),
                            )
                            cur = _current
                            cur_lap = cur.lap
                            # Dentro del mismo lock: quien vea la vuelta nueva
                            # ya la encuentra en el historial.
                            completada = _is_live(cur) and _registrar_vuelta(
                                prev_lap, cur, _consumo.actualizar(cur))
                        _vigilar_reinicio(cur)
                        _vigilar_final(cur, now_t)
                        _corner.update(cur.wx, cur.wz, cur.speed, cur.brake)
                        _key = (cur.track, cur.track_layout)
                        if cur.track and _corner_map.key != _key:
                            _corner_map.reset(_key, _AC_ROOT)
                            print(f"[Curvas] Mapa de {cur.track}: {_corner_map.source}")
                        if not cur.in_pitlane:
                            _corner_map.learn(cur.spline, cur.lap, _corner.raw)

                        # ── Splits reales desde transiciones de sector (SHM) ───
                        if "sector_index" in p and _is_live(cur):
                            _ingest_sector(cur.sector_index, cur.last_sector_ms, cur.lap)

                        # ── Mini-sector zone tracking + mid-lap projection ─────
                        if _is_live(cur) and cur.session == 2 and cur.spline > 0 and cur.speed > 5:
                            zone_now = time.time()
                            new_zone = int(cur.spline * _N_ZONES) % _N_ZONES
                            fire_proj = False
                            with _zone_lock:
                                if _zone_current != new_zone:
                                    if _zone_current >= 0 and _zone_entry_t > 0:
                                        elapsed = zone_now - _zone_entry_t
                                        if 0.3 <= elapsed <= 60.0:
                                            _zone_cur_lap[_zone_current] = elapsed
                                    # Fire mid-lap projection at ~50% and ~75% of track
                                    if new_zone in (10, 15):
                                        fire_proj = True
                                    _zone_current = new_zone
                                    _zone_entry_t = zone_now
                            if fire_proj:
                                threading.Thread(target=_project_lap_time, daemon=True).start()

                        if completada:
                            threading.Thread(target=_finalize_zone_lap, daemon=True).start()

                        if not _race_started and _is_live(cur) and cur_lap >= 1 and cur.speed > 10:
                            _race_started = True

                        if _is_live(cur):
                            _run_spotter(cur)
                            _check_fast_alerts(cur, src_name)
                        else:
                            _reset_spotter()

            except Exception as e:
                # FileNotFoundError es transitorio (rename atómico del SHM reader) y
                # no se loguea — pero antes esto hacía `continue`, saltándose el
                # bloque de detección de timeout de más abajo. Si el archivo
                # desaparecía y NUNCA volvía (ej. ac_shm_reader.exe crasheó), cada
                # iteración volvía a caer en FileNotFoundError y _connected se
                # quedaba en True para siempre — el reset de desconexión nunca
                # corría. Ahora solo se omite el log; el timeout sigue evaluándose.
                if not isinstance(e, FileNotFoundError):
                    # No tragar errores en silencio: 1 log cada 30 s como máximo
                    if now_t - globals().get("_telem_err_t", 0.0) > 30.0:
                        globals()["_telem_err_t"] = now_t
                        print(f"[Telem] ERROR procesando paquete: {type(e).__name__}: {e}")

            # Timeout detection — file hasn't updated in TIMEOUT_SECS
            if _connected and was_connected and last_fast_mtime > 0:
                if now_t - last_fast_mtime > TIMEOUT_SECS:
                    print("[Telem] Sin señal AC (timeout)...")
                    _reset_spotter()
                    _connected    = False
                    was_connected = False

        time.sleep(0.04)

# ─── Alert engine ────────────────────────────────────────────────────────────────

def _can_alert(key: str, cd: Optional[float] = None) -> bool:
    c = cd if cd is not None else COOLDOWN.get(key, 30.0)
    now = time.time()
    with _alert_times_lock:            # BUG FIX: was un-locked, alerts could double-fire
        if now - _alert_times.get(key, 0.0) >= c:
            _alert_times[key] = now
            return True
    return False


def _gap_seconds(t: Telemetry, car: dict) -> float:
    diff = t.spline - car.get("spline", t.spline)
    if diff > 0.5:    diff -= 1.0
    elif diff < -0.5: diff += 1.0
    avg = (t.speed / 3.6 + car.get("speed", t.speed) / 3.6) / 2
    if avg < 5 or t.track_len < 100:
        return 99.9
    return abs(diff) * t.track_len / avg


_bridge_limitation_warned = False


def _avisar(aviso: Optional["radio.Aviso"], ttl: Optional[float] = None) -> None:
    """Dice un aviso. Seguridad (críticos, daños, bloqueos) con prioridad 1:
    pasa aunque esté en silencio; lo crítico aguanta más esperando la recta."""
    if aviso is None:
        return
    urgente = aviso.importancia == radio.CRITICO
    seguridad = urgente or aviso.clave in ("dano", "bloqueo", "fuera")
    marca = aviso.marca
    _say(aviso.texto, priority=1 if seguridad else 2, ttl=ttl or (90 if urgente else None),
         al_descartar=(lambda: _memoria.olvidar(marca)) if marca else None)


def _devolver_posicion(previa: int, contada: int) -> None:
    """El puesto que se iba a decir no sonó: vuelve a estar por contar."""
    global _pos_dicha
    if _pos_dicha == contada:
        _pos_dicha = previa


def _check_fast_alerts(t: Telemetry, src_name: str):
    """Detección de eventos cortos (bloqueo de frenos, salida de pista) que
    necesitan muestrearse en el loop rápido de telemetría (~40ms) — llamarlas
    desde _check_proactive_alerts (cada 6s) las perdía casi siempre: un
    bloqueo de frenos dura bien menos de un segundo."""
    global _was_off_track, _on_track_since, _bridge_limitation_warned, \
           _session_off_track_count, _session_lockup_count
    # Sin corte por vuelta: en la vuelta de salida (lap 0) también se avisa de
    # salidas de pista y bloqueos. Solo se exige movimiento (fuera del menú).
    if t.speed < 2:
        return

    # El bridge (widget Python dentro de AC, fallback cuando el lector SHM no
    # está disponible) no expone numberOfTyresOut/brake/wheelSlip por su API
    # — tyres_out/brake/slip_* quedan siempre en 0 ahí, así que salida de
    # pista y bloqueo de frenos no son detectables en ese modo. Antes fallaba
    # en silencio (nunca disparaba, sin avisar que la cobertura era parcial).
    if src_name != "SHM":
        if not _bridge_limitation_warned:
            print("[Fast-alerts] Modo Bridge activo — salida de pista y "
                  "bloqueo de frenos no se detectan en este modo (requiere SHM).")
            _bridge_limitation_warned = True
        return

    # Salida de pista — flanco con histéresis, no cooldown compartido. Corre
    # en el loop rápido (~40ms) para no perderse excursiones cortas, así que
    # ruedas oscilando justo en el umbral (piano/curb) sí pueden flickear
    # varias veces por segundo — exige _OFF_TRACK_REARM_S de pista continua
    # antes de poder re-disparar, en vez de re-armar en el primer tick "on
    # track" (que dispararía de nuevo con el próximo micro-flicker).
    is_off_now = t.tyres_out >= OFF_TRACK_WHEELS_WARN and not t.in_pitlane
    now = time.time()
    if is_off_now:
        if not _was_off_track:
            # Él ya sabe que se salió: solo el modo entrenador lo comenta, con
            # cooldown para los pianos de Spa y caducidad corta.
            if _nivel_radio == "entrenador" and _can_alert("off_track") and _pasa(t)(radio.NORMAL):
                _avisar(radio.Aviso(radio.NORMAL, _memoria.frase("fuera_pista"), "fuera"), ttl=8)
            _was_off_track = True
            _session_off_track_count += 1
        _on_track_since = 0.0
    elif _was_off_track:
        if _on_track_since == 0.0:
            _on_track_since = now
        elif now - _on_track_since >= _OFF_TRACK_REARM_S:
            _was_off_track = False

    # Bloqueo de frenos — rule-based (primera pasada, ver umbral arriba).
    if t.brake > LOCKUP_BRAKE_THRESHOLD:
        slips = dict(zip(radio.RUEDAS, (t.slip_fl, t.slip_fr, t.slip_rl, t.slip_rr)))
        rueda, peor = max(slips.items(), key=lambda kv: kv[1])
        if peor > LOCKUP_SLIP_THRESHOLD and _can_alert("brake_lockup"):
            _session_lockup_count += 1
            _avisar(radio.aviso_bloqueo(_memoria, rueda, time.time(), _pasa(t)), ttl=8)


def _damage_verdict(t: Telemetry) -> str:
    """'box' | 'seguir' | '' (escala AC 0-100)."""
    return radio.veredicto_dano((t.dmg_front, t.dmg_rear, t.dmg_left, t.dmg_right, t.dmg_centre))


def _check_damage_alert(t: Telemetry) -> None:
    """Choque (subida brusca) o daño acumulado, con consejo de boxes.

    Se llama también en vuelta 0 y con el coche parado: antes
    `_check_proactive_alerts` salía con `t.lap < 1 or t.speed < 2` y un golpe
    en la vuelta de salida (o quedarse parado tras chocar) no decía nada."""
    global _prev_dmg_max, _prev_dmg_parts, _session_crash_count
    cur = (t.dmg_front, t.dmg_rear, t.dmg_left, t.dmg_right, t.dmg_centre)
    # Si el auto YA venía dañado (p. ej. izquierda 82%) y otro golpe sube el
    # morro de 28% a 59%, el máximo global no cambia; comparar por pieza para
    # no tragarse ese segundo impacto.
    prev = _prev_dmg_parts if _prev_dmg_max > 0 else (0.0, 0.0, 0.0, 0.0, 0.0)
    max_dmg = max(cur)
    subidas = [c - p for c, p in zip(cur, prev)]
    ahora = time.time()
    if max(subidas) >= 15.0 and _can_alert("crash_reaction"):
        _session_crash_count += 1
        zona = radio.ZONAS_DANO[subidas.index(max(subidas))]
        _avisar(radio.aviso_dano(_memoria, zona, _damage_verdict(t) or "leve", True, ahora), ttl=90)
    elif max_dmg > DAMAGE_WARN:
        zona = radio.ZONAS_DANO[cur.index(max_dmg)]
        _avisar(radio.aviso_dano(_memoria, zona, _damage_verdict(t) or "seguir", False, ahora))
    elif max_dmg < 5:
        _avisar(radio.dano_reparado(_memoria))
    _prev_dmg_max = max_dmg
    _prev_dmg_parts = cur


def _check_proactive_alerts():
    global _prev_position, _pos_dicha
    with _lock:
        t = _current

    if not _connected or not _is_timed_session(t.session) or not t.track:
        return
    if t.lap < 1 or t.speed < 2:
        # En vuelta 0 (salida de pits / tanda nueva) o parado tras un choque
        # los demás avisos pueden esperar, pero el de daños NO.
        if _is_live(t):
            _check_damage_alert(t)
        return

    pasa, ahora = _pasa(t), time.time()

    # Seguridad primero; todo sale de la telemetría, sin LLM.
    _check_damage_alert(t)
    # Tras la bandera no hay nada que ahorrar. Sin ir primero, el resumen puede
    # haber sonado con el líder todavía en su vuelta: ahí aún queda carrera.
    if not (_race_finished and (_final.en_meta or _final.lider_al_cero is None)):
        _avisar(radio.aviso_combustible(_memoria, t.fuel_laps, _faltan_vueltas(t), ahora, pasa))
    temps = (t.tyre_fl, t.tyre_fr, t.tyre_rl, t.tyre_rr)
    _avisar(radio.aviso_gomas(_memoria, temps, *_parse_tyre_range(t.car), ahora, pasa))
    _avisar(radio.aviso_desgaste(
        _memoria, min(t.tyre_wear_fl, t.tyre_wear_fr, t.tyre_wear_rl, t.tyre_wear_rr), ahora, pasa))

    # ── Pérdida de dos o más puestos de golpe (solo carrera) ───────────────
    if _prev_position > 0 and t.position > 0 and t.session == 2:
        if t.position - _prev_position >= 2 and pasa(radio.NORMAL) and _can_alert("dirty_move"):
            previa, ahora_en = _pos_dicha or _prev_position, t.position
            _pos_dicha = ahora_en            # que la vuelta no lo repita
            _say(_memoria.frase("puestos", **radio.dicho_puesto(ahora_en)),
                 al_descartar=lambda: _devolver_posicion(previa, ahora_en))
    _prev_position = t.position


# ─── Mid-lap projection ──────────────────────────────────────────────────────────

def _project_lap_time():
    """Called when crossing zone 10 (~50%) and zone 15 (~75%). Projects final lap time."""
    with _lock:
        t = _current
    if (_nivel_radio != "entrenador" or not _mejor_valida(t.best_lap_ms)
            or not _is_timed_session(t.session)):
        return
    with _zone_lock:
        completed = sum(v for v in _zone_cur_lap if v is not None)
        n_comp    = sum(1 for v in _zone_cur_lap if v is not None)
        # Estimate remaining using best zone times; skip zones with no reference
        remaining = sum(_zone_best[i] for i in range(_N_ZONES)
                        if _zone_cur_lap[i] is None and _zone_best[i] is not None)
        n_rem_ref = sum(1 for i in range(_N_ZONES)
                        if _zone_cur_lap[i] is None and _zone_best[i] is not None)
    if n_comp < 6 or n_rem_ref < 3:    # need enough data both sides
        return
    projected = completed + remaining
    delta     = projected - (t.best_lap_ms / 1000)
    if abs(delta) < 0.04:              # too small to mention
        return
    if -0.1 <= delta <= 0.3 or not _pasa(t)(radio.DETALLE) or not _can_alert("midlap_proj"):
        return
    # Corto y que caduque: una proyección dicha 20 s después ya es otra vuelta.
    clave = "proy_mejor" if delta < 0 else "proy_peor"
    _say(_memoria.frase(clave, n=radio.diferencia(delta)), ttl=12)


# ─── Session briefing ────────────────────────────────────────────────────────────

def _session_briefing(t: Telemetry):
    """UNA frase con algo útil (combustible o lo que se sabe de él), o nada.
    Sin LLM: nada de alerones ni presiones inventadas."""
    texto = radio.briefing(victor_memory.entrada(t.track, t.car), t.fuel_laps, _faltan_vueltas(t))
    if texto:
        _say(texto, ttl=60)


# ─── Lo que el bucle principal ve pasar (puro, sin estado global) ───────────

@dataclass(frozen=True)
class _Visto:
    """Lo que el bucle recuerda entre dos miradas a la telemetría."""
    vuelta: Optional[int] = None    # vueltas completadas la última vez
    mejor_ms: float = 0.0           # la mejor de AC antes de cerrar la siguiente
    sesion: int = -1
    combinacion: tuple = ()         # pista, trazado y coche
    reloj_ms: float = 0.0
    agotado: bool = False           # el reloj de la carrera corrió y llegó a cero
    terminada: bool = False


def _mejor_valida(*tiempos: float) -> float:
    """La menor vuelta de verdad; 0 si no hay. AC usa 0 o un número enorme
    para «todavía ninguna»."""
    return min((x for x in tiempos if 30_000 < x < 3_600_000), default=0.0)


def _paso_carrera(antes: _Visto, t: Telemetry, ahora_s: float = 0.0
                  ) -> tuple[_Visto, Optional[tuple[int, float, float]], bool]:
    """(lo visto ahora, vuelta recién cerrada o None, si cayó la bandera).

    La vuelta es (número, tiempo, mejor que había antes). Solo cuenta un avance
    de una: al conectar a media carrera no se anuncia una vuelta vieja.

    La bandera, solo en carreras por tiempo: el primer cruce de meta después de
    que el reloj pasara de >0 a <=0, una vez. En las carreras por vueltas el
    lector no entrega ni el total ni la bandera (time_left es siempre -1), así
    que no se sabe cuándo acaban y no se adivina."""
    combinacion = (t.track, t.track_layout, t.car)
    # Otra sesión, pista o coche, o las vueltas retroceden: nada de antes cuenta.
    if ((t.session, combinacion) != (antes.sesion, antes.combinacion)
            or (antes.vuelta is not None and t.lap < antes.vuelta)):
        antes = _Visto(sesion=t.session, combinacion=combinacion)
    cruce = antes.vuelta is not None and t.lap == antes.vuelta + 1
    cerrada = None
    if cruce and t.last_lap_ms > 30000:
        cerrada = (t.lap, t.last_lap_ms, antes.mejor_ms)
    fin = cruce and antes.agotado and not antes.terminada
    # Con el reloj otra vez en positivo (salida nueva) deja de estar agotado.
    agotado = (t.session == 2 and _restante_ms(t, ahora_s) <= 0
               and (antes.agotado or antes.reloj_ms > 0))
    ahora = _Visto(vuelta=t.lap, mejor_ms=t.best_lap_ms, sesion=t.session,
                   combinacion=combinacion, reloj_ms=t.time_left, agotado=agotado, terminada=antes.terminada or fin)
    return ahora, cerrada, fin


# ─── Lap announcement ────────────────────────────────────────────────────────────

_prev_best_lap_ms = 0.0


def _announce_lap(lap_num: int, time_ms: float, fuel_used: float, pos: int,
                  mejor_previo_ms: float = 0.0, mejor_ac_ms: float = 0.0):
    """Fin de vuelta sin LLM y solo si hay algo que decir."""
    if time_ms < 30000:
        return

    with _lock:
        t = _current
        tiempos = [r.time_ms for r in _lap_history][-4:]

    global _prev_best_lap_ms, _pos_dicha, _deltas_previos
    # Récord SOLO si mejora una vuelta ANTERIOR. AC ya pone best_lap_ms = esta
    # vuelta al cruzar la meta, así que la vuelta 1 salía siempre "récord".
    if lap_num <= 1:
        _prev_best_lap_ms = 0.0
    # La referencia es la mejor de verdad: la de AC antes de este cruce (Victor
    # puede haber llegado tarde) o la mejor que él haya visto.
    previo = _mejor_valida(mejor_previo_ms) or _prev_best_lap_ms
    # Si tras cruzar la mejor de AC es peor que esta vuelta, no se la contó
    # (un corte): ni es récord ni sirve de referencia.
    anulada = _mejor_valida(mejor_ac_ms) > time_ms
    _prev_best_lap_ms = previo if anulada else _mejor_valida(previo, time_ms)

    deltas = None
    if len(t.last_splits) == len(t.best_splits) == 3:
        deltas = [t.last_splits[i] - t.best_splits[i] for i in range(3)]
    zona = None
    with _zone_lock:
        if _last_zone_deltas and _last_zone_deltas[0][0] >= 0.2 and lap_num >= 3:
            perdida, idx = _last_zone_deltas[0]
            zona = (_zone_label_for(t.track, idx), perdida)

    delante, detras = _rivales(t, al_cruzar=True)
    candidatos = radio.fin_de_vuelta(
        sesion=t.session, vuelta=lap_num, tiempo_ms=time_ms,
        mejor_previo_ms=0.0 if anulada else previo,
        mejor_ms=previo, posicion=pos, posicion_dicha=_pos_dicha,
        rivales=[r for r in (delante, detras) if r], deltas=deltas,
        deltas_previos=_deltas_previos, tiempos=tiempos, nivel=_nivel_radio,
        cada=cfg.LAP_TIME_EVERY, zona=zona)
    aviso = radio.elegir(_memoria, candidatos, time.time(), _pasa(t))
    # Lo que se calla se descarta: la posición se da por contada igual.
    previa = _pos_dicha
    _pos_dicha, _deltas_previos = pos, deltas
    if aviso:
        def no_sono(marca=aviso.marca, era_puesto=aviso.clave == "posicion"):
            if marca:
                _memoria.olvidar(marca)
            if era_puesto:
                _devolver_posicion(previa, pos)
        _say(aviso.texto, ttl=20, al_descartar=no_sono)

    # Gap mode: lo pidió él, así que se dice aunque haya pelea.
    if _gap_mode and t.lap >= 2 and (delante or detras):
        _say(radio.responder("gap", _foto(t)).texto, ttl=20)


# ─── Post-race debrief ───────────────────────────────────────────────────────────

def _post_race_debrief(t: Telemetry, laps: list):
    """Al final: el resultado y UNA cosa por mejorar. Sin LLM."""
    if not laps:
        return
    validas = [r.time_ms for r in laps if r.time_ms > 0]
    best_lap_ms = min(validas, default=0)
    final_pos = laps[-1].pos or t.position
    caida = 0.0
    if len(validas) >= 6:
        caida = (sum(validas[-3:]) - sum(validas[:3])) / 3000.0
    with _zone_lock:
        zone_d = list(_last_zone_deltas)
    zona = _zone_label_for(t.track, zone_d[0][1]) if zone_d else ""

    texto = radio.debrief(final_pos, zona, zone_d[0][0] if zone_d else 0.0, caida)
    _say(texto, ttl=60)

    victor_memory.record_debrief(t.track, t.car, best_lap_ms=best_lap_ms,
                                 worst_zone_label=zona, debrief_note=texto)


# ─── Respuestas sin LLM ───────────────────────────────────────────────────────────

def _fmt_lap(ms: float) -> str:
    if ms <= 0:
        return "sin tiempo"
    m, sec = divmod(ms / 1000.0, 60)
    return f"{int(m)}:{sec:06.3f}" if m >= 1 else f"{sec:.3f}"


def _local_reply(kind: str, t: Telemetry) -> str:
    """Respuesta determinista desde la telemetría."""
    return radio.responder(kind, _foto(t)).texto


# ─── Voice command processor ─────────────────────────────────────────────────────

_MUTE_KW     = {"cállate","silencio","para","basta","quiet","callate"}
_UNMUTE_KW   = {"habla","vuelve","informame","continúa","resume","sigue"}
_MUTE_STRONG_KW   = {"cállate","callate","silencio","quiet","modo silencio"}
_UNMUTE_STRONG_KW = {"vuelve a hablar","ya puedes hablar","puedes hablar","informame","infórmame"}
_REPEAT_KW   = {"repite","otra vez","qué dijiste","repeat","say again","no te escuché"}
_STATUS_KW   = {"estado","update","qué pasa","cómo vamos","full status","dame un status","resumen"}
_FUEL_KW     = {"combustible","fuel","gasolina","nafta","cuánto fuel","cuántas vueltas","cuánto queda"}
_GAP_KW      = {"gap","gaps","brecha","diferencia","cuánto le llevo","distancia","cuánto hay",
                "el de adelante","el de delante","el de atrás","el de detrás","rival","rivales"}
_GRADOS_KW   = {"grados","qué temperatura","a qué temperatura","temperaturas exactas"}
_DELANTE_KW  = {"el de adelante","el de delante","de delante","de adelante"}
_DETRAS_KW   = {"el de atrás","el de detrás","de atrás","de detrás"}
_TYRE_KW     = {"grados","neumáticos","neumático","neomáticos","neumas","gomas","llantas","cauchos","ruedas",
                "tires","tyres","temperatura","desgaste","presión"}
_PIT_KW      = {"pit","pitstop","boxes","cuándo entro","ventana","estrategia","strategy"}
_POS_KW      = {"posición","donde estoy","position","puesto","lugar","cómo voy"}
_SECTOR_KW   = {"sector","sectores","dónde pierdo","dónde gano","análisis"}
_DMG_KW      = {"daño","daños","dañado","roto","damage","carrocería","suspensión","accidente","golpe","choque"}
_SETUP_KW    = {"setup","configuración","alerón","balance","frenada","presiones","mapa"}
_GAP_MODE_KW = {"modo gap","gap mode","dime los gaps","activa gap mode","activa gaps"}
_NO_GAP_KW   = {"para gaps","para los gaps","stop gaps","desactiva gaps","desactiva los gaps",
                "quita los gaps","no más gaps","sin gaps"}


_KW_ACCENTS = str.maketrans("áéíóúüÁÉÍÓÚÜ", "aeiouuaeiouu")
_KW_PUNCT = str.maketrans({c: " " for c in ".,;:¿?¡!\"'()-"})


def _norm_cmd(text: str) -> str:
    """minúsculas, sin tildes ni puntuación, espacios colapsados."""
    return " ".join(text.lower().translate(_KW_ACCENTS).translate(_KW_PUNCT).split())


def _words(text: str) -> set:
    return set(_norm_cmd(text).split())


def _kw_hit(text: str, kws: set) -> bool:
    """True si `text` contiene alguna keyword de `kws`.

    Antes se hacía `set(text.split()) & kws`: las keywords de VARIAS palabras
    ("modo gap", "para gaps", "otra vez", "cuánto queda") nunca coincidían, y
    las tildes que el STT pone o no pone ("cómo vamos" vs "como vamos",
    "dónde estoy" vs "donde estoy") rompían el match. Ahora se compara el texto
    normalizado con límites de palabra."""
    padded = f" {_norm_cmd(text)} "
    return any(f" {_norm_cmd(k)} " in padded for k in kws)


def _handle_voice(wav_path: str):
    global _muted, _gap_mode, _nivel_radio, _ultimo_detalle
    if not _voice_lock.acquire(blocking=False):
        print("[STT] Procesando respuesta anterior — audio descartado.", flush=True)
        Path(wav_path).unlink(missing_ok=True)
        return
    try:
        _t0 = time.monotonic()
        print("[STT] Transcribiendo...", flush=True)
        text = _transcribe(wav_path)
        if not text or len(text.strip()) < 3:
            print("[STT] Sin voz reconocible.")
            return

        has_wake, text = victor_wake.has_wake_word(text)
        if not has_wake:
            print(f"[STT] Sin 'Victor' — ignorado: '{text}'")
            return
        if len(text.strip()) < 3:
            # Solo dijo "Victor" (o algo casi vacío después de sacar el wake
            # word) — sin esto caía al prompt "libre" con una pregunta en
            # blanco, gastando una llamada al LLM para nada.
            print("[STT] Solo 'Victor' — sin comando, ignorado.")
            return

        print(f"[Piloto] {text}")
        hit = lambda kws: _kw_hit(text, kws)

        # ── Quick local commands (no LLM) ──
        # Gap mode ANTES que mute: "para los gaps" contiene "para" (mute) y
        # silenciaba a Victor en vez de desactivar el gap mode.
        if hit(_NO_GAP_KW):
            _gap_mode = False
            _say("Gap mode desactivado.", pedida=True)
            return

        if hit(_GAP_MODE_KW):
            _gap_mode = True
            _say("Gap mode activo.", pedida=True)
            return

        # Nivel de charla y "más detalle": solo si la frase entera es la orden.
        orden = radio.comando(text)
        if orden == "detalle":
            _say(_ultimo_detalle or "No hay nada que ampliar.", pedida=True)
            return
        if orden:
            _nivel_radio = radio.ajustar_nivel(_nivel_radio, orden)
            if orden == "mas":
                _muted = False
            _say({"importante": "Vale, solo lo importante.", "normal": "Vale, radio normal.",
                  "entrenador": "Modo entrenador."}[_nivel_radio], priority=0)
            return

        n_words = len(_words(text))
        # "para"/"basta"/"sigue"/"resume" son palabras comunes en preguntas
        # normales ("¿para cuántas vueltas me alcanza?" silenciaba a Victor).
        # Solo cuentan como orden si el comando es corto.
        if hit(_MUTE_STRONG_KW) or (n_words <= 2 and hit(_MUTE_KW)):
            _muted = True
            _say("Me callo. Solo spotter y urgencias.", priority=0)
            return

        if hit(_UNMUTE_STRONG_KW) or (n_words <= 3 and hit(_UNMUTE_KW)):
            _muted = False
            _say("Estoy de vuelta.", priority=0)
            return

        if hit(_REPEAT_KW):
            _say(_last_message if _last_message else "Sin mensajes previos.", priority=0)
            return

        # ── Preguntas: datos = respuesta local; estrategia y abiertas = LLM ──
        with _lock:
            t = _current

        kind = next((k for k, kws in (
            ("status", _STATUS_KW), ("fuel", _FUEL_KW), ("gap", _GAP_KW), ("tyres", _TYRE_KW),
            ("pit", _PIT_KW), ("pos", _POS_KW), ("sector", _SECTOR_KW), ("damage", _DMG_KW),
            ("setup", _SETUP_KW)) if hit(kws)), "free")
        lado = "delante" if hit(_DELANTE_KW) else "detras" if hit(_DETRAS_KW) else ""
        local = radio.responder(kind, _foto(t), pide_grados=hit(_GRADOS_KW), lado=lado)
        respuesta, _ultimo_detalle = local.texto, local.detalle

        if kind in ("pit", "setup", "free"):
            prompt = f"{_ctx()}\n\n"
            if kind == "pit":
                prompt += f"Conclusión de estrategia: {local.texto}\n"
            elif kind == "setup":
                prompt += _get_setup_context(t.car, t.track, t.track_layout, t.fuel,
                                             t.tyre_compound, 0, t.track_len)[0] + "\n"
            prompt += f"Pregunta del piloto: {text}"
            # LLM local (CPU) solo donde aporta: preguntas abiertas y setup.
            reply = _groq(prompt, max_tokens=80, allow_local=kind in ("free", "setup"))
            final = radio.respuesta_llm(kind, reply, prompt, local)
            if radio.palabras(reply) and final.texto in (local.texto, radio.SIN_RESPUESTA_CORTA):
                print(f"[Piloto] respuesta del LLM sin usar (larga o con cifras que no están "
                      f"en los datos): '{reply}'")
            respuesta, _ultimo_detalle = final.texto, final.detalle

        # Para poder diagnosticar reportes de "Victor se demora" sin adivinar:
        # tiempo total desde que terminó de grabar hasta que hay respuesta lista.
        print(f"[Piloto] respuesta lista en {time.monotonic()-_t0:.2f}s")
        _say(respuesta, pedida=True)

    finally:
        _voice_lock.release()
        Path(wav_path).unlink(missing_ok=True)

# ─── Audio capture ───────────────────────────────────────────────────────────────

_PREFER_MIC = ("jbl", "headset", "headphone", "auricular", "bluetooth", "microphone", "mic",
               "cavs",       # Raptor Lake cAVS — real HDA hardware mic/headphone jack
               )
def _build_speech_gate() -> Optional["victor_ears.SpeechGate"]:
    """Carga Silero VAD + calibración aprendida por tools/teach_victor.py.
    Si el modelo no está disponible, devuelve None — el llamador debe caer al
    gate por amplitud de v6 en vez de dejar a Victor sordo."""
    try:
        cal = cfg.load_calibration()
        vad = victor_ears.SileroVad(cfg.SILERO_VAD_PATH)
        return victor_ears.SpeechGate(
            vad,
            vad_threshold=cal["vad_threshold"],
            vad_end_threshold=cal["vad_end_threshold"],
            confirm_frames=cal["vad_confirm_frames"],
            rms_prefilter=cal["rms_prefilter"],
            silence_frames=int(SILENCE_SECS * SAMPLE_RATE / CHUNK_FRAMES),
            max_frames=int(MAX_REC_SECS * SAMPLE_RATE / CHUNK_FRAMES),
        )
    except Exception as e:
        print(f"[Mic] Silero VAD no disponible ({e}) — cae a gate por amplitud v6.")
        return None


def _audio_worker():
    """Capture audio via arecord subprocess — avoids PyAudio/PipeWire hanging when AC runs.
    Gate real (Silero VAD, ver victor_ears.py) en vez del umbral de amplitud de v6:
    el ruido de motor/tráfico es de banda ancha y alta amplitud, así que un gate por
    RMS puro grababa ruido en vez de voz. Silero mira la ESTRUCTURA espectral de voz
    humana — el motor queda por debajo del umbral aunque su RMS sea alto."""
    import subprocess as _sp

    # Wait for startup TTS to finish
    _deadline = time.time() + 10.0
    while time.time() < _deadline:
        if _tts_busy.is_set():
            while _tts_busy.is_set():
                time.sleep(0.05)
            break
        time.sleep(0.05)
    time.sleep(0.5)

    RATE       = SAMPLE_RATE          # 16000 Hz
    CHUNK_B    = CHUNK_FRAMES * 2      # 2 bytes per int16 sample
    SAMPLE_W   = 2
    ARECORD_CMD = ["arecord", "-D", "default", "-f", "S16_LE",
                   "-r", str(RATE), "-c", "1", "-t", "raw", "-"]

    gate = _build_speech_gate()
    print(f"[Mic] arecord @ {RATE}Hz mono (PipeWire default) — "
          f"gate: {'Silero VAD' if gate else 'amplitud (fallback)'}")

    # Fallback legacy (solo si Silero no cargó) — mismo comportamiento que v6.
    voice_thresh   = VOICE_AMP_MIN
    silence_thresh = SILENCE_AMP_MIN

    while True:
        try:
            proc = _sp.Popen(ARECORD_CMD, stdout=_sp.PIPE, stderr=_sp.DEVNULL)
        except Exception as e:
            print(f"[Mic] arecord no disponible: {e}. Retry 10s...")
            time.sleep(10)
            continue

        if gate is None:
            # Calibrate noise floor (0.5 s) — solo en modo fallback
            cal_chunks = max(1, int(0.5 * RATE / CHUNK_FRAMES))
            cal_rms = []
            for _ in range(cal_chunks):
                raw = proc.stdout.read(CHUNK_B)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                cal_rms.append(float(np.sqrt(np.mean(arr ** 2))))
            noise_floor    = float(np.mean(cal_rms)) if cal_rms else 80.0
            voice_thresh   = max(VOICE_AMP_MIN,   noise_floor * 4.0)
            silence_thresh = max(SILENCE_AMP_MIN, noise_floor * 1.8)
            print(f"[Mic] Ruido base: {noise_floor:.0f} RMS → "
                  f"voz≥{voice_thresh:.0f} silencio<{silence_thresh:.0f}")
        else:
            gate.reset()

        pre: deque[bytes]  = deque(maxlen=PRE_CHUNKS)
        frames: list[bytes] = []
        recording      = False
        silence_start: Optional[float] = None
        voice_run      = 0

        try:
            while True:
                raw = proc.stdout.read(CHUNK_B)
                if not raw or len(raw) < CHUNK_B:
                    raise IOError("arecord stream ended")

                since_tts = time.time() - _tts_finished_at
                muted_now = _tts_busy.is_set() or since_tts < TTS_MIC_SUPPRESS  # anti-eco de la propia voz

                if gate is not None:
                    if muted_now:
                        pre.append(raw)
                        continue
                    arr = np.frombuffer(raw, dtype=np.int16)
                    event = gate.push(arr)
                    if event == "start":
                        _pilot_talking.set()
                        frames = list(pre) + [raw]
                        print("[Mic] Grabando (VAD)...", flush=True)
                    elif event == "still_recording":
                        frames.append(raw)
                    elif event == "stop":
                        _pilot_talking.clear()
                        frames.append(raw)
                        if len(frames) * CHUNK_FRAMES / RATE >= 0.35:
                            _save_wav(frames, SAMPLE_W, RATE)
                        else:
                            print("[Mic] Grabación muy corta, descartada.")
                        frames = []
                        pre.clear()
                    else:
                        pre.append(raw)
                    continue

                # ── Fallback legacy por amplitud (solo si Silero no cargó) ──
                arr       = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                amp       = float(np.sqrt(np.mean(arr ** 2)))

                if not recording:
                    pre.append(raw)
                    if amp >= voice_thresh and not muted_now:
                        voice_run += 1
                        if voice_run >= MIN_VOICE_CHUNKS:
                            recording     = True
                            _pilot_talking.set()
                            frames        = list(pre)
                            silence_start = None
                            voice_run     = 0
                            print("[Mic] Grabando...", flush=True)
                    else:
                        voice_run = 0
                else:
                    frames.append(raw)
                    if amp >= silence_thresh:
                        silence_start = None
                    else:
                        if silence_start is None:
                            silence_start = time.time()
                        elif time.time() - silence_start >= SILENCE_SECS:
                            if len(frames) >= MIN_REC_CHUNKS:
                                _save_wav(frames, SAMPLE_W, RATE)
                            else:
                                print("[Mic] Grabación muy corta, descartada.")
                            recording = False; frames = []; silence_start = None; pre.clear()
                            _pilot_talking.clear()
                    if len(frames) * CHUNK_FRAMES / RATE >= MAX_REC_SECS:
                        _save_wav(frames, SAMPLE_W, RATE)
                        recording = False; frames = []; silence_start = None; pre.clear()
                        _pilot_talking.clear()

        except Exception as e:
            print(f"[Mic] Error: {e}")
        finally:
            _pilot_talking.clear()
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                pass
        time.sleep(2)


def _save_wav(frames: list[bytes], sw: int, rate: int = SAMPLE_RATE):
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            tmp = f.name
        with wave.open(tmp, "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(sw); wf.setframerate(rate)
            wf.writeframes(b"".join(frames))
        _voice_q.put(tmp)
    except Exception as e:
        print(f"[Mic] WAV error: {e}")

# ─── Main ────────────────────────────────────────────────────────────────────────

def main():
    global _car_db, _pre_race_done, _race_finished
    print("=" * 60)
    print("  VICTOR — AC Race Engineer v7")
    print("  Pre-race | Spotter | Strategy | Damage | Voice | Memoria")
    print("=" * 60)

    print(f"[Brain] Backends: {_brain.status()}")
    print(f"[Config] .env cargados: {[str(p) for p in cfg.ENV_FILES_USED] or 'ninguno'}")
    if not any(b.available() for b in _brain.backends):
        print("[WARN] Ningún backend de LLM tiene API key — Victor responderá solo con "
              "datos de telemetría. Pon tus keys en ~/.config/victor/victor.env "
              "(ver .env.example) o define VICTOR_ENV_FILE.")
    victor_brain.preload_local_stt()
    if cfg.LOCAL_LLM_MODEL:
        threading.Thread(target=victor_brain.ensure_local_llm, daemon=True, name="llm-local").start()

    # start.sh stop manda SIGTERM: sin esto, morir a mitad de una frase dejaba
    # el juego con el volumen agachado hasta reiniciarlo.
    import atexit, signal
    atexit.register(_ducker.restore)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    print("[DB] Cargando base de datos de carros AC...", end=" ", flush=True)
    _car_db = _build_car_db()
    print(f"{len(_car_db)} carros indexados.")

    _load_piper()
    threading.Thread(target=_tts_worker,    daemon=True, name="tts").start()
    _say("Victor activo.", priority=1)
    threading.Thread(target=_file_worker,  daemon=True, name="telem").start()
    threading.Thread(target=_audio_worker, daemon=True, name="audio").start()

    last_alert_chk  = 0.0
    visto = _Visto()

    try:
        while True:
            # Voice query
            try:
                wav = _voice_q.get_nowait()
                threading.Thread(target=_handle_voice, args=(wav,), daemon=True).start()
            except queue.Empty:
                pass

            with _lock:
                t = replace(_current)

            # Session briefing — fires at start of any timed session (solo en pista)
            # speed < 50: si Victor arranca con el coche ya en pista (reinicio a
            # mitad de carrera) no repite el briefing de 20 s.
            if (_is_timed_session(t.session) and t.track and t.fuel > 0
                    and not _pre_race_done and _connected and _is_live(t)
                    and t.speed < 50
                    and _can_alert("session_brief")):
                _pre_race_done = True
                threading.Thread(target=_session_briefing, args=(t,), daemon=True).start()

            # Lap completion
            cerrada, bandera = None, False
            if _connected and _is_live(t):
                visto, cerrada, bandera = _paso_carrera(visto, t, time.time())
            if cerrada:
                vuelta, tiempo_ms, mejor_previo = cerrada
                with _lock:
                    recs = list(_lap_history)
                rec = next((r for r in reversed(recs) if r.lap == vuelta), None)
                threading.Thread(
                    target=_announce_lap,
                    args=(vuelta, tiempo_ms, rec.fuel_used if rec else 0.0, t.position,
                          mejor_previo, t.best_lap_ms),
                    daemon=True,
                ).start()

            # Race finish detection — fire debrief once
            if bandera and _race_started and not _race_finished:
                _race_finished = True
                with _lock:
                    laps_snap = list(_lap_history)
                threading.Thread(
                    target=_post_race_debrief, args=(t, laps_snap), daemon=True
                ).start()

            if _deferred_msgs and not _tts_busy.is_set():
                _drenar_diferidos(time.time())

            # Proactive alerts every 6 s (solo con el juego en pista)
            now = time.time()
            if now - last_alert_chk >= 6.0:
                last_alert_chk = now
                if _connected and _is_live(t) and not _tts_busy.is_set():
                    threading.Thread(target=_check_proactive_alerts, daemon=True).start()

            time.sleep(0.05)

    except KeyboardInterrupt:
        print("\n[Victor] Apagando...")
        _ducker.restore()
        _tts_pq.put((99, None))


if __name__ == "__main__":
    main()
