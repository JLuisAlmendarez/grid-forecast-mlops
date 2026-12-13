import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from testcontainers.community.redis import RedisContainer

from features.compute import TEMP_LEAD_1D, TEMP_LEAD_2D

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def demand() -> pd.Series:
    """40 días donde el valor es el número de hora: cada feature se puede calcular a mano."""
    hours = pd.date_range("2026-06-01", periods=24 * 40, freq="h", tz="UTC")
    return pd.Series(np.arange(1000.0, 1000.0 + len(hours)), index=hours)


@pytest.fixture
def temperature(demand: pd.Series) -> pd.DataFrame:
    n = len(demand)
    return pd.DataFrame(
        {TEMP_LEAD_1D: np.arange(n, dtype=float), TEMP_LEAD_2D: np.arange(n, dtype=float) + 0.5},
        index=demand.index,
    )


@pytest.fixture(scope="session")
def server() -> Iterator[RedisContainer]:
    """Un Redis real, uno para toda la corrida."""
    with RedisContainer("redis:8.12.2-alpine") as container:
        yield container
