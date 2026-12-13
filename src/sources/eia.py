"""Demanda por hora de la EIA (Form EIA-930)."""

from typing import Any, Literal

import httpx
import pandas as pd

from sources.http import SourceError, get_json

URL = "https://api.eia.gov/v2/electricity/rto/region-data/data/"
PAGE_SIZE = 5000  # máximo que devuelve la API

Series = Literal["D", "DF"]  # demanda real y pronóstico oficial del día siguiente


class EiaClient:
    def __init__(self, client: httpx.Client, api_key: str) -> None:
        self._client = client
        # La key va en un header y no en la URL, para que no aparezca en logs ni en errores.
        self._headers = {"X-Api-Key": api_key}

    def fetch(
        self, region: str, start: pd.Timestamp, end: pd.Timestamp, series: Series = "D"
    ) -> pd.Series:
        """MWh por hora en UTC, con ambos extremos incluidos. Un valor nulo queda como NaN."""
        rows: list[dict[str, Any]] = []
        while True:
            page, total = self._page(region, start, end, series, offset=len(rows))
            rows.extend(page)
            if not page or len(rows) >= total:
                break
        hours = pd.to_datetime([r["period"] for r in rows], format="%Y-%m-%dT%H", utc=True)
        values = [float("nan") if r["value"] is None else float(r["value"]) for r in rows]
        result = pd.Series(values, index=hours, dtype=float, name=region)
        return result[~result.index.duplicated(keep="last")].sort_index()

    def _page(
        self, region: str, start: pd.Timestamp, end: pd.Timestamp, series: Series, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        body = get_json(
            self._client,
            URL,
            [
                ("frequency", "hourly"),
                ("data[0]", "value"),
                ("facets[respondent][]", region),
                ("facets[type][]", series),
                ("start", start.strftime("%Y-%m-%dT%H")),
                ("end", end.strftime("%Y-%m-%dT%H")),
                ("sort[0][column]", "period"),
                ("sort[0][direction]", "asc"),
                ("offset", str(offset)),
                ("length", str(PAGE_SIZE)),
            ],
            self._headers,
        )
        try:
            return body["response"]["data"], int(body["response"]["total"])
        except (KeyError, TypeError, ValueError) as error:
            raise SourceError("EIA: la respuesta cambió de formato") from error
