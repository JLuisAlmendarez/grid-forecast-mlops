# grid-forecast-mlops

Un feature store pequeño para pronosticar la demanda eléctrica de 5 regiones de EE. UU. con 24 horas de anticipación, con datos que llegan cada hora.

**Estado:** funciona completo. El `feature-job` llena el feature store cada hora, el modelo se entrena con DVC y se registra en MLflow, y la API lo sirve desde un AKS con despliegue aprobado a mano, rollback automático y observabilidad. El clúster es efímero: se enciende para usarlo y se destruye, así que la API pública normalmente está apagada.

![Prueba de carga: la API pasa de 2 a 6 réplicas](docs/img/prueba-de-carga.gif)

## Resultados

| Qué | Resultado |
| --- | --- |
| Error del modelo (MAPE, 12 meses de backtesting) | De 2.85% a 4.20% según la región; 52% mejor o más que la regla ingenua |
| Prueba de carga en el AKS | 150 requests por segundo durante 4 minutos: 46,424 en total, 0 errores |
| Latencia de `/predict` en esa prueba | Mediana de 4 ms, p95 de 11 ms, p99 de 31 ms |
| Escalado | De 2 a 6 réplicas en unos 4 minutos desde que empieza la carga |
| Despliegue | Unos 3 minutos y medio del push a la versión nueva en internet |
| Rollback | Una versión rota se revirtió sola; 178 de 178 requests respondieron bien durante la prueba |
| Alerta de frescura | Con el job pausado, se disparó 15 minutos después de pasar de 3 horas |
| Costo | Unos 0.26 USD por hora con el clúster encendido; presupuesto de 10 USD al mes |

La prueba de carga corre dentro del clúster y entra directo a la API: mide el servicio y el escalado, no la red de internet ni el Gateway.

## Cómo funciona

Cada corrida del `feature-job`:

1. Descarga de la EIA los últimos 8 días de demanda de cada región, y de Open-Meteo el pronóstico de temperatura.
2. Revisa las horas que usan las features: faltantes, valores en cero o negativos y saltos de más de 30%. Una región con datos malos no se escribe y no detiene a las demás.
3. Escribe un hash por región en Redis (`features:region:ERCO`, con TTL de 4 horas) y un Parquet por hora en el almacén offline.
4. Pide una predicción por región a la API y la guarda en Parquet. Cuando la EIA publica la demanda de esa hora, calcula el error.

Como siempre descarga los 8 días, la misma corrida sirve para llenar un Redis vacío.

## Correrlo en local

Hace falta [uv](https://docs.astral.sh/uv/), Docker y una [API key de la EIA](https://www.eia.gov/opendata/register.php) (gratuita).

```bash
cp .env.example .env   # y pon tu EIA_API_KEY
make job               # inicia Redis y corre el job
docker exec grid-redis redis-cli HGETALL features:region:ERCO
```

Para ver la API y el drift: `make api` y `make drift`, que bajan de MLflow el modelo `champion`.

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

## Observabilidad

La API y los jobs mandan trazas a Tempo y escriben logs en JSON con su `trace_id`; en Grafana se salta de un log a su traza y de regreso. Las métricas del job pasan por Redis y las publica la API, porque el pod del job ya no existe cuando Prometheus lee.

| Alerta | Se dispara cuando |
| --- | --- |
| `FeaturesAtrasadas` | La última demanda usada tiene más de 3 horas, durante 15 minutos |
| `LatenciaAlta` | El p95 de `/predict` pasa de 50 ms durante 5 minutos |
| `DriftDelModelo` | El MAPE de 24 horas de una región pasa del doble que en el backtesting, con al menos 12 horas medidas |
| `DriftDeFeatures` | Más de la mitad de las features de una región tienen drift (aviso) |

La alerta de frescura con el CronJob pausado:

![Alerta de frescura disparada en las 5 regiones](docs/img/alerta-frescura.png)

El drift de las features lo mide Evidently cada día y en cada encendido: compara las últimas 24 horas servidas con las mismas semanas del año anterior. El umbral es una distancia de Wasserstein de 1.5 desviaciones estándar. En un año de datos buenos daría avisos falsos cerca del 6% de los días, y detecta 91% de los días con la demanda inflada 30%.

La primera medición con datos acumulados en el AKS (14 de diciembre de 2026, 12 horas) disparó `DriftDeFeatures` en NYIS, con 56% de las features. Era un cambio real: el pronóstico promedio era de 15 °C, contra 0 °C en las mismas semanas de 2025, y la demanda media de 24 horas era 14% menor.

El dashboard y las alertas son código (`k8s/apps/observability`). `k8s/validate.sh` prueba cada alerta con series inventadas.

## Capturas

Tomadas el 14 de diciembre de 2026, con el AKS encendido.

**El dashboard de Grafana**, con la alerta de drift de NYIS activa. El error real sigue vacío porque necesita predicciones de 24 horas antes.

![Dashboard de Grafana con el estado, la antigüedad de las features y el drift por región](docs/img/dashboard.png)

**El reporte de Evidently** de esa misma alerta:

![Reporte de drift de NYIS: 5 de 9 columnas cambiaron](docs/img/drift.png)

**Una predicción** en `/docs`, y las features que la API lee de Redis:

![Predicción para NYIS en la documentación de la API](docs/img/api-docs.png)

![Features de NYIS guardadas en Redis](docs/img/redis.png)

**De un log a su traza:** el `trace_id` del log en Loki abre la misma petición en Tempo.

![Un log en Loki junto a su traza en Tempo](docs/img/log-a-traza.png)

![Traza de /predict: Redis y la inferencia, 4.35 ms en total](docs/img/traza-predict.png)

**Argo CD**, con las 13 aplicaciones sincronizadas y sanas:

![Aplicaciones en Argo CD](docs/img/argocd.png)

**Un despliegue** que espera aprobación en GitHub:

![Workflow detenido hasta que se apruebe el environment aks](docs/img/aprobacion.png)

**MLflow en Azure ML:** el modelo registrado, con el commit y los datos que lo produjeron, y los candidatos que se compararon ([resultados](docs/adr/0003-modelo-y-baselines.md#comparación-de-modelos)).

![Modelo demand-forecaster, versión 1](docs/img/mlflow.png)

![Experimento demand-forecaster-search](docs/img/experimentos.png)

## Limitaciones

- **El error real y el drift necesitan horas de uso.** Una predicción se compara 24 horas después, y el drift pide 12 horas de features en los últimos 7 días. Con un clúster que se enciende por ratos, esos paneles suelen estar vacíos. El drift ya se midió con datos del AKS; el error real solo se ha probado en local, con predicciones simuladas.
- **El modelo no le gana siempre a la EIA.** En ERCO, MISO y NYIS el pronóstico oficial es mejor.
- **Solo 5 regiones, con una temperatura por región.** No usa viento, sol ni precios.
- **Redis tiene una sola réplica.** Si se cae, `/predict` responde 503 hasta que vuelve.
- **Las alertas se ven en Grafana y Alertmanager, pero no avisan por correo ni chat.**
- **El certificado es autofirmado** y el navegador avisa al entrar.
- **El reentrenamiento se lanza a mano.** Una alerta de drift no lo dispara.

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
| `src/monitoring` | El job de drift, con Evidently |
| `src/telemetry` | Logs en JSON y trazas, para la API y los jobs |
| `infra/terraform/base` | Resource group, storage y permisos de datos |
| `infra/terraform/aks-ephemeral` | Clúster de AKS, en su propio grupo. Cobra por hora: se enciende para usarlo y se destruye |
| `infra/terraform/ci-credentials` | Identidad de GitHub Actions en Azure, sin secretos (OIDC) |
| `docs/adr` | Decisiones de diseño: [OIDC sin secretos](docs/adr/0001-oidc-sin-secretos.md), [clúster efímero](docs/adr/0002-cluster-efimero.md), [modelo y referencias](docs/adr/0003-modelo-y-baselines.md), [MLflow](docs/adr/0004-mlflow-en-azure-ml.md) y [ONNX](docs/adr/0005-servir-en-onnx.md) |
| `k8s/bootstrap` | Argo CD y la Application raíz |
| `k8s/platform` | Las Applications de Argo CD: Prometheus, Grafana, Loki, Tempo, OTel, el Gateway y las apps |
| `k8s/apps` | Redis, el feature-job, la API, el drift, las alertas y el dashboard, con Kustomize |
| `k8s/load-test` | Prueba de carga con k6 (`make load-test`) |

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
