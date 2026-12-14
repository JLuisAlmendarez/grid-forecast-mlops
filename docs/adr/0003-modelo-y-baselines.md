# ADR 0003: un modelo sencillo, medido contra dos referencias

- **Estado:** aceptado
- **Fecha:** 2026-12-13

## Contexto

El proyecto muestra cómo se opera un modelo, no un récord de precisión. Aun así, sin una referencia no se puede saber si el modelo sirve ni decidir de forma automática si se publica.

## Decisión

Un solo `HistGradientBoostingRegressor` de scikit-learn para las 5 regiones. No predice MWh, sino la razón entre la demanda y el promedio reciente de la región a esa hora, para que los patrones no dependan de su tamaño.

Se mide con un año de backtesting, mes por mes, entrenando solo con lo que ya se conocía al predecir, contra dos referencias:

- **La regla ingenua** (la misma hora de hace una semana) es obligatoria: si alguna región mejora menos de 20%, el modelo no se registra.
- **El pronóstico oficial de la EIA** es informativo.

| MAPE | Modelo | Regla ingenua | EIA |
| --- | --- | --- | --- |
| CISO | 3.6% | 7.6% | 8.9% |
| ERCO | 3.1% | 7.7% | 1.8% |
| MISO | 2.8% | 7.3% | 2.5% |
| NYIS | 4.2% | 9.3% | 2.7% |
| PJM | 3.5% | 8.7% | 3.5% |

### Comparación de modelos

`make experiments` midió 15 candidatos y los registró en MLflow, en el experimento `demand-forecaster-search`. Se comparan con los 12 meses anteriores al backtesting (de diciembre de 2024 a noviembre de 2025), para no elegir con los mismos meses con los que se reporta el error.

| Candidato | MAPE | Peor región |
| --- | --- | --- |
| 1200 iteraciones | 3.15% | 3.66% |
| 127 hojas | 3.17% | 3.71% |
| Mínimo 200 datos por hoja | 3.17% | 3.71% |
| **Actual** (600 iteraciones, 63 hojas) | **3.18%** | **3.73%** |
| Aprende lento | 3.18% | 3.74% |
| Mínimo 20 datos por hoja | 3.19% | 3.74% |
| Aprende rápido | 3.20% | 3.76% |
| Regularizado | 3.20% | 3.75% |
| 31 hojas | 3.22% | 3.81% |
| Un modelo por región | 3.22% | 3.59% |
| Error cuadrático | 3.24% | 3.69% |
| 200 iteraciones | 3.29% | 4.02% |
| Random forest | 3.64% | 4.63% |
| Sin temperatura | 4.07% | 5.08% |
| Lineal | 4.88% | 5.73% |

Se queda el actual: el mejor baja el error 0.03 puntos y tarda el doble en entrenar. Los ajustes casi no mueven el resultado; lo que más cuenta es la temperatura, que quita casi un punto de error.

## Alternativas

- **Un modelo por región:** ayuda a la peor región, pero el error total no baja y serían cinco modelos que validar, versionar y servir.
- **Redes neuronales o modelos de series de tiempo:** más cómputo y más dependencias, sin que el proyecto lo necesite.
- **Partir los datos al azar:** mezcla pasado y futuro, y da un error menor que el real.

## Consecuencias

- El modelo mejora entre 52% y 61% a la regla ingenua, pero en ERCO, MISO y NYIS el pronóstico de la EIA es mejor. En PJM empatan.
- Exigir el mínimo en cada región evita que un buen promedio esconda una región mala.
- La temperatura de una sola ciudad representa a toda la región. Es la mejora más clara si algún día importa la precisión.
