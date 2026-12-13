# grid-forecast-mlops

Un feature store pequeño para pronosticar la demanda eléctrica de 5 regiones de EE. UU. con 24 horas de anticipación, con datos que llegan cada hora.

**Estado:** el `feature-job` corre en el AKS y el modelo se entrena con DVC y se registra en MLflow desde GitHub Actions. La API ya sirve el modelo en local; faltan su despliegue con aprobación y la observabilidad de la aplicación.

## Cómo funciona hoy

Cada corrida del `feature-job`:

1. Descarga de la EIA los últimos 8 días de demanda de cada región, y de Open-Meteo el pronóstico de temperatura.
2. Revisa las horas que usan las features: faltantes, valores en cero o negativos y saltos de más de 30%. Una región con datos malos no se escribe y no detiene a las demás.
3. Escribe un hash por región en Redis (`features:region:ERCO`, con TTL de 4 horas) y un Parquet por hora en el almacén offline.

Como siempre descarga los 8 días, la misma corrida sirve para llenar un Redis vacío.

## Correrlo en local

Hace falta [uv](https://docs.astral.sh/uv/), Docker y una [API key de la EIA](https://www.eia.gov/opendata/register.php) (gratuita).

```bash
cp .env.example .env   # y pon tu EIA_API_KEY
make job               # inicia Redis y corre el job
docker exec grid-redis redis-cli HGETALL features:region:ERCO
```

`make` muestra todos los comandos, también los que encienden y apagan el AKS.

## Modelo

Un solo `HistGradientBoostingRegressor` para las 5 regiones. Backtesting de 12 meses sucesivos (de diciembre de 2025 a noviembre de 2026), entrenando cada uno solo con lo anterior. MAPE, en las mismas horas para los tres:

| Región | Modelo | Hace una semana a esta hora | Pronóstico oficial de la EIA |
| --- | --- | --- | --- |
| CISO | 3.60% | 7.58% | 8.93% |
| ERCO | 3.07% | 7.74% | 1.80% |
| MISO | 2.85% | 7.27% | 2.52% |
| NYIS | 4.20% | 9.33% | 2.71% |
| PJM | 3.50% | 8.71% | 3.50% |

Mejora al menos 52% a la regla ingenua en cada región. Al pronóstico oficial lo supera en CISO y lo empata en PJM; en ERCO, MISO y NYIS el oficial es mejor. En NYIS, junio y julio pasan de 5%. El detalle por mes está en `reports/backtest.csv`.

`UV_ENV_FILE=.env dvc repro` corre todo: descarga, features, entrenamiento, evaluación y export a ONNX. Los parámetros están en `params.yaml`. El export falla si alguna región no mejora 20% a la regla ingenua o si ONNX difiere de scikit-learn en más de 0.1%.

`make train` corre lo que haya cambiado y sube los resultados. Al llegar a `main`, `model.yml` repite las validaciones y, si el modelo es nuevo, lo registra en MLflow (Azure ML) como `champion`.

## Pruebas

```bash
make test                            # todo; la integración levanta un Redis con Docker
uv run pytest -m "not integration"   # solo unitarias
make test-infra                      # infraestructura, con Azure simulado, y tflint
```

## Evitar data leakage

Cada feature usa solo lo que se sabía al predecir, y una prueba basada en propiedades lo comprueba:

- La EIA publica con unas 1.5 horas de retraso, así que la última demanda usada es la de 2 horas antes. No hay lag de 24 horas.
- Para entrenar se usa la API *previous runs* de Open-Meteo, que guarda el pronóstico emitido 1 y 2 días antes de cada hora. La de *historical forecast* pega las primeras horas de cada corrida y daría al modelo una temperatura casi observada.
- En la máxima y la mínima del día, las horas posteriores a la pronosticada usan el pronóstico de 2 días: el de 1 día aún no existía.

## Estructura

| Carpeta | Contenido |
| --- | --- |
| `src/features` | Features y validaciones, como funciones puras que comparten el entrenamiento y el job |
| `src/sources` | Clientes de EIA y Open-Meteo, y descarga de la historia |
| `src/feature_job` | El job: escribe en Redis y en Parquet |
| `src/training` | Dataset, entrenamiento, backtesting y export a ONNX |
| `src/api` | La API: `/predict`, `/features` y `/health`. Sirve el modelo `champion` en ONNX; pruébala con `make job` y `make api` |
| `infra/terraform/base` | Resource group, storage y permisos de datos |
| `infra/terraform/aks-ephemeral` | Clúster de AKS, en su propio grupo. Cobra por hora: se enciende para usarlo y se destruye |
| `infra/terraform/ci-credentials` | Identidad de GitHub Actions en Azure, sin secretos (OIDC) |
| `docs/adr` | Decisiones de diseño: [OIDC sin secretos](docs/adr/0001-oidc-sin-secretos.md), [clúster efímero](docs/adr/0002-cluster-efimero.md), [modelo y referencias](docs/adr/0003-modelo-y-baselines.md), [MLflow](docs/adr/0004-mlflow-en-azure-ml.md) y [ONNX](docs/adr/0005-servir-en-onnx.md) |
| `k8s/bootstrap` | Argo CD y la Application raíz |
| `k8s/platform` | Las Applications de Argo CD: Prometheus, Grafana, Loki, Tempo, OTel, el Gateway y las apps |
| `k8s/apps` | Redis, el feature-job y la API, con Kustomize |

## Infraestructura con OpenTofu

El estado vive en Azure Storage, con un contenedor por módulo y sin llaves de acceso. `infra/bootstrap-state.sh` crea ese storage una sola vez. GitHub Actions aplica `base` en cada push; el AKS se enciende y se apaga a mano con el workflow `tofu-aks`, que además lo destruye cada noche; `ci-credentials` se aplica a mano. Con el clúster encendido, `infra/bootstrap-cluster.sh` instala Argo CD y le entrega `k8s/platform`. También crea los Secrets de las apps con los valores de `.env` (`infra/load-secrets.sh`).

Cada módulo lee sus valores de un `terraform.tfvars` que Git ignora, no de variables de la terminal:

```bash
cd infra/terraform/base
cp terraform.tfvars.example terraform.tfvars   # el archivo dice con qué comando sacar cada valor
tofu init
tofu plan
```

En GitHub Actions los mismos valores salen de las variables del repo.
