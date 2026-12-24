"""Fallos de la radio directa encontrados en la revisión.

Cada prueba reproduce uno: fallaba antes del arreglo.
"""
from __future__ import annotations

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
