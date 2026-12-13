"""Regiones del modelo, con la ciudad cuya temperatura representa a cada una."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Region:
    code: str  # código de balancing authority en la EIA
    city: str
    latitude: float
    longitude: float
    timezone: str  # la demanda sigue la hora local, no UTC


REGIONS: dict[str, Region] = {
    r.code: r
    for r in (
        Region("ERCO", "Dallas", 32.78, -96.80, "America/Chicago"),
        Region("CISO", "Los Ángeles", 34.05, -118.24, "America/Los_Angeles"),
        Region("PJM", "Filadelfia", 39.95, -75.17, "America/New_York"),
        Region("MISO", "Chicago", 41.88, -87.63, "America/Chicago"),
        Region("NYIS", "Nueva York", 40.71, -74.01, "America/New_York"),
    )
}
