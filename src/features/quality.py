"""Validaciones de la demanda antes de publicar features."""

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd

# Cambio relativo máximo entre dos horas seguidas. De junio a diciembre de 2026 el mayor cambio
# real en las 5 regiones fue de 23% (CISO, al ponerse el sol).
MAX_HOURLY_JUMP = 0.30

ProblemKind = Literal["missing", "non_positive", "jump"]


@dataclass(frozen=True)
class Problem:
    kind: ProblemKind
    hour: pd.Timestamp
    detail: str


def check_demand(demand: pd.Series, hours: pd.DatetimeIndex) -> list[Problem]:
    """Revisa solo las horas que usan las features; lista vacía significa que se puede escribir."""
    one_hour = pd.Timedelta(hours=1)
    values = dict(zip(hours, demand.reindex(hours).to_numpy(dtype=float), strict=True))
    problems: list[Problem] = []
    for hour, value in values.items():
        if np.isnan(value):
            problems.append(Problem("missing", hour, "sin dato"))
            continue
        if value <= 0:
            problems.append(Problem("non_positive", hour, f"{value:.0f} MWh"))
            continue
        previous = values.get(hour - one_hour)
        if previous is not None and previous > 0:
            jump = abs(value - previous) / previous
            if jump > MAX_HOURLY_JUMP:
                problems.append(Problem("jump", hour, f"{jump:.0%} en una hora"))
    return problems


def clean_history(demand: pd.Series) -> pd.Series:
    """Deja en NaN los valores imposibles de la historia de una región, para no entrenar con ellos.

    La EIA tiene horas en cero (NYIS) y desbordes de entero (PJM en octubre de 2021, con 2,147
    millones de MWh). Nunca se rellenan: las filas que dependen de ellas se descartan.
    """
    median = demand[demand > 0].median()
    plausible = demand.where((demand > median / 4) & (demand < median * 4))
    # Pico aislado: salta respecto a la hora anterior y también respecto a la siguiente.
    before = (plausible / plausible.shift(1) - 1).abs() > MAX_HOURLY_JUMP
    after = (plausible / plausible.shift(-1) - 1).abs() > MAX_HOURLY_JUMP
    return plausible.mask(before & after)
