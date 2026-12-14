"""La comparación: qué columnas cambiaron entre dos conjuntos de datos."""
# pyright: basic
# Evidently no publica tipos completos.

from dataclasses import dataclass
from typing import Any

import pandas as pd
from evidently import DataDefinition, Dataset, Report
from evidently.presets import DataDriftPreset, DataSummaryPreset

from features.compute import FEATURE_COLUMNS
from features.matrix import SCALE, model_matrix

PREDICTION = "prediction"
# La hora, el día y el festivo no pueden tener drift: salen del calendario.
COLUMNS = tuple(name for name in FEATURE_COLUMNS if name.startswith(("demand_", "temp_")))

# Distancia de Wasserstein en desviaciones estándar. Con el 0.1 que Evidently trae por defecto, un
# día siempre es distinto de cuatro semanas. Con 1.5, en un año de datos buenos avisaría 6% de los
# días, y detecta 91% de los días con la demanda inflada 30%.
THRESHOLD = 1.5

# La referencia se guarda con margen para elegir las semanas al comparar.
REFERENCE_HISTORY = pd.Timedelta(days=400)
YEAR = pd.Timedelta(days=364)  # 52 semanas: conserva el día de la semana
AROUND = pd.Timedelta(days=14)


@dataclass(frozen=True)
class Drift:
    share: float  # parte de las columnas que pasa el umbral
    scores: dict[str, float]
    html: str


def build_reference(dataset: pd.DataFrame, model: Any) -> pd.DataFrame:
    """El último año del entrenamiento, con lo que el modelo predice para él."""
    recent = dataset[dataset["target_hour"] > dataset["target_hour"].max() - REFERENCE_HISTORY]
    prediction = model.predict(model_matrix(recent)) * recent[SCALE].to_numpy()
    columns = ["region", "target_hour", *COLUMNS]
    return recent[columns].assign(**{PREDICTION: prediction}).reset_index(drop=True)


def same_weeks_last_year(
    reference: pd.DataFrame, region: str, target_hour: pd.Timestamp
) -> pd.DataFrame:
    """Dos semanas antes y después de la misma fecha del año anterior.

    Comparar contra todo el año confundiría el cambio de estación con drift.
    """
    middle = target_hour - YEAR
    hours = reference["target_hour"]
    return reference[
        (reference["region"] == region) & hours.between(middle - AROUND, middle + AROUND)
    ]


def compare(current: pd.DataFrame, reference: pd.DataFrame) -> Drift:
    columns = [c for c in (*COLUMNS, PREDICTION) if c in current and current[c].notna().any()]
    definition = DataDefinition(numerical_columns=columns)
    report = Report(
        [
            DataDriftPreset(num_method="wasserstein", num_threshold=THRESHOLD, drift_share=0.5),
            DataSummaryPreset(),  # faltantes, mínimos y máximos
        ]
    ).run(
        Dataset.from_pandas(current[columns], definition),
        Dataset.from_pandas(reference[columns], definition),
    )
    scores = {
        metric["config"]["column"]: float(metric["value"])
        for metric in report.dict()["metrics"]
        if metric["config"]["type"].endswith(":ValueDrift")
    }
    if set(scores) != set(columns):
        raise RuntimeError("Evidently no devolvió el drift de todas las columnas")
    drifted = sum(score > THRESHOLD for score in scores.values())
    return Drift(drifted / len(scores), scores, report.get_html_str(as_iframe=False))
