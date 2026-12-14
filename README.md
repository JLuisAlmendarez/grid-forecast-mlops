# grid-forecast-mlops

Pronostica cuánta electricidad van a consumir 5 regiones de Estados Unidos dentro de 24 horas, con datos que llegan cada hora. El modelo es sencillo a propósito: el proyecto trata de todo lo que necesita alrededor para funcionar en producción.

![Prueba de carga: la API pasa de 2 a 6 réplicas](docs/img/prueba-de-carga.gif)

**Estado:** funciona completo. El clúster se enciende para usarlo y se destruye, así que la API pública normalmente está apagada.

**Contenido:** [Objetivos](#objetivos) · [Resultados](#resultados) · [Cómo funciona](#cómo-funciona) · [El feature store](#el-feature-store) · [El modelo](#el-modelo) · [El entrenamiento](#el-entrenamiento) · [Servir y desplegar](#servir-y-desplegar) · [Observabilidad](#observabilidad) · [Limitaciones](#limitaciones) · [Correrlo en local](#correrlo-en-local)

## Objetivos

La electricidad casi no se almacena: hay que generarla en el momento en que se consume. Por eso los operadores de la red necesitan saber con un día de anticipación cuánta demanda habrá en cada hora.

Entrenar un modelo para eso es la parte corta. El proyecto busca resolver lo que viene después:

1. **Usar los mismos datos al entrenar y al predecir**, sin que el modelo vea información que no existía en ese momento.
2. **Mantener las features al día**, con un job que corre cada hora y rechaza los datos malos.
3. **Saber de dónde salió cada modelo:** con qué código, datos y parámetros se entrenó.
4. **Desplegar sin miedo:** con pruebas, aprobación humana y regreso automático a la versión anterior si algo falla.
5. **Enterarse cuando algo se degrada:** datos atrasados, respuestas lentas, entradas distintas a las del entrenamiento o errores más grandes de lo esperado.
6. **Gastar poco:** menos de 10 USD al mes, con una infraestructura que se crea y se destruye con un comando.

Las regiones son operadores reales de la red. Cada una se representa con la temperatura de una ciudad:

| Código | Operador | Ciudad de la temperatura |
| --- | --- | --- |
| `ERCO` | ERCOT, Texas | Dallas |
| `CISO` | CAISO, California | Los Ángeles |
| `PJM` | PJM, del Atlántico medio al Medio Oeste | Filadelfia |
| `MISO` | MISO, centro del país | Chicago |
| `NYIS` | NYISO, Nueva York | Nueva York |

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

![Arquitectura: el feature-job llena el feature store, la API lo lee para predecir y el entrenamiento publica el modelo en MLflow](docs/img/arquitectura.svg)

Hay dos caminos que comparten el mismo código de features:

- **Cada hora:** el `feature-job` descarga datos nuevos, calcula las features y las guarda. La API las lee y responde con una predicción.
- **Cuando hace falta un modelo nuevo:** se entrena con la historia desde 2021, se evalúa, se registra en MLflow y se despliega.

## El feature store

Una *feature* es un dato ya preparado para el modelo, como «la demanda promedio de las últimas 24 horas». El feature store es el lugar donde esas features se calculan una sola vez, se guardan y se reparten a quien las necesite.

### Por qué hace falta

Sin él, el entrenamiento calcularía las features de una forma y la API de otra. Cualquier diferencia, como una hora corrida o un promedio con otra ventana, haría que el modelo recibiera en producción algo distinto de lo que aprendió. No daría ningún error: solo predeciría peor. Ese problema se llama *training-serving skew*.

Aquí se evita así:

- **Una sola función las calcula.** `compute_features` ([`src/features/compute.py`](src/features/compute.py)) la usan tanto el entrenamiento como el job de cada hora.
- **Las features llevan versión.** Si el modelo y la API no usan la misma, la API no arranca y Kubernetes conserva la versión anterior.
- **La API no calcula features.** Solo lee de Redis lo que el job ya preparó; por eso responde en milisegundos.

### Dos almacenes, dos usos

| | Online (Redis) | Offline (Parquet en Azure Storage) |
| --- | --- | --- |
| Guarda | Solo lo más reciente de cada región | Todas las horas publicadas |
| Para qué | Responder predicciones en milisegundos | Entrenar, medir el drift y calcular el error real |
| Cuánto dura | Caduca a las 4 horas | Sobrevive aunque se destruya el clúster |

La caducidad es una protección: si el job deja de correr, la API responde 503 en vez de predecir con datos viejos. Así se ven las features de Nueva York en Redis:

![Features de NYIS guardadas en Redis](docs/img/redis.png)

### Las 13 features

| Grupo | Features | Por qué ayudan |
| --- | --- | --- |
| Misma hora, días anteriores | `demand_lag_48h`, `demand_lag_168h`, `demand_same_hour_avg_7d` | La demanda se repite por hora del día y por día de la semana |
| Nivel reciente | `demand_last`, `demand_avg_24h`, `demand_max_24h` | Muestran si la región viene consumiendo más o menos de lo normal |
| Temperatura pronosticada | `temp_fc_c`, `temp_fc_max_day`, `temp_fc_min_day` | El aire acondicionado y la calefacción mueven la demanda |
| Calendario | `hour`, `weekday`, `is_holiday`, `day_of_year` | No se consume igual un lunes que un domingo o un festivo |

### Qué hace el job cada hora

1. Descarga de la EIA los últimos 8 días de demanda de cada región, y de Open-Meteo el pronóstico de temperatura.
2. Revisa las horas que usan las features: faltantes, valores en cero o negativos y saltos de más de 30%. Una región con datos malos no se escribe y no detiene a las demás.
3. Escribe las features en los dos almacenes.
4. Pide una predicción por región a la API y la guarda. Cuando la EIA publica la demanda de esa hora, calcula el error.

Como siempre descarga los 8 días, la misma corrida sirve para llenar un Redis vacío cuando se crea un clúster nuevo.

### Sin ver el futuro

Un modelo que al entrenar usa datos que no existían al predecir (*data leakage*) parece muy bueno y falla en producción. Cada feature usa solo lo que se sabía en ese momento, y una prueba automática lo comprueba:

- **La demanda llega tarde.** La EIA publica con unas 1.5 horas de retraso, así que la última demanda usada es la de 2 horas antes. Por lo mismo no hay feature de «hace 24 horas»: al predecir, esa hora apenas está empezando.
- **La temperatura es la pronosticada, no la que hubo.** Para entrenar se usa la API *previous runs* de Open-Meteo, que guarda el pronóstico emitido 1 y 2 días antes de cada hora. La de *historical forecast* daría al modelo una temperatura casi observada.
- **La máxima y la mínima del día también.** Las horas posteriores a la pronosticada usan el pronóstico de 2 días antes, porque el de 1 día aún no existía.

## El modelo

Es un `HistGradientBoostingRegressor` de scikit-learn: 600 árboles de decisión pequeños que se entrenan en fila. El primero hace una estimación gruesa y cada uno de los siguientes aprende a corregir el error que dejaron los anteriores. Funciona bien con tablas de datos como esta, se entrena en un procesador normal y responde en menos de un milisegundo.

Un solo modelo sirve para las 5 regiones.

### Predice una proporción, no MWh

PJM consume más de cinco veces lo que Nueva York. Para que un mismo patrón sirva en las dos, el modelo no predice la demanda directamente, sino **cuánto se va a alejar del promedio de esa región a esa hora** en los últimos días. Las demandas de entrada también se dividen entre ese promedio. Con las features de la imagen de Redis:

| Paso | Valor |
| --- | --- |
| Promedio de NYIS a esa hora (`demand_same_hour_avg_7d`) | 16,209 MWh |
| Última demanda conocida, entre ese promedio | 17,856 ÷ 16,209 = 1.10 |
| Temperatura pronosticada | 16.1 °C |
| Lo que predice el modelo | 1.036 (3.6% arriba del promedio) |
| **Predicción final** | 1.036 × 16,209 = **16,790 MWh** |

### Qué tan bueno es

El error se mide con el MAPE: en promedio, qué porcentaje se aleja la predicción de la demanda real. Se compara con dos referencias, en las mismas horas:

| Región | Modelo | Hace una semana a esta hora | Pronóstico oficial de la EIA |
| --- | --- | --- | --- |
| CISO | 3.60% | 7.58% | 8.93% |
| ERCO | 3.07% | 7.74% | 1.80% |
| MISO | 2.85% | 7.27% | 2.52% |
| NYIS | 4.20% | 9.33% | 2.71% |
| PJM | 3.50% | 8.71% | 3.50% |

- **Contra la regla ingenua** (repetir lo de hace una semana), el error baja entre 52% y 61%. Si no le ganara, no haría falta un modelo.
- **Contra el pronóstico oficial**, gana en CISO y empata en PJM; en ERCO, MISO y NYIS el oficial es mejor.

El promedio esconde meses difíciles: en Nueva York, junio y julio pasan de 5%. El detalle está en [`reports/backtest.csv`](reports/backtest.csv).

## El entrenamiento

### Los datos

Son 245,565 filas, una por región y hora, de abril de 2021 a diciembre de 2026. La historia empieza ahí porque desde entonces hay pronósticos de temperatura emitidos 2 días antes.

La EIA trae errores, como horas en cero o un valor de 2,147 millones de MWh. Esos valores se descartan junto con las filas que dependen de ellos; nunca se rellenan con un dato inventado.

Si existen features que el job ya publicó, el entrenamiento las usa en lugar de recalcularlas: la EIA corrige sus cifras después, y lo publicado es lo que de verdad se sabía. El modelo actual todavía no incluye ninguna, porque se entrenó antes de que el job empezara a acumularlas.

### El pipeline

DVC encadena las etapas y guarda la versión de los datos junto con el commit. Si algo cambia, solo repite lo que depende de ese cambio.

| Etapa | Qué hace |
| --- | --- |
| `download` | Descarga la historia de demanda y de pronósticos de temperatura |
| `offline` | Trae las features que el job publicó |
| `features` | Limpia los datos y arma el dataset de entrenamiento |
| `train` | Entrena el modelo final con toda la historia |
| `evaluate` | Mide el error con 12 meses de backtesting |
| `export` | Convierte el modelo a ONNX y lo rechaza si no cumple los mínimos |

### Qué papel tiene cada herramienta

| Herramienta | Qué hace |
| --- | --- |
| **scikit-learn** | Entrena el modelo, en una computadora normal o en GitHub Actions |
| **DVC** | Ordena las etapas y guarda la versión de los datos |
| **MLflow** | Registra parámetros, métricas y modelos, y señala cuál es el `champion` |
| **Azure ML** | Hospeda ese MLflow, para que siga ahí cuando se destruye el clúster |

Azure ML no pone el cómputo: entrenar tarda minutos en un procesador, así que no hace falta pagar máquinas en la nube. El porqué está en el [ADR 0004](docs/adr/0004-mlflow-en-azure-ml.md).

### Cómo se evalúa

Partir los datos al azar mezclaría pasado y futuro. En su lugar se simula lo que habría pasado en la vida real, mes por mes, de diciembre de 2025 a noviembre de 2026:

1. Se entrena solo con lo que ya se conocía antes de que empezara el mes.
2. Se predice ese mes completo.
3. Se avanza un mes y se repite.

Son 12 entrenamientos que cubren todas las estaciones. El modelo que se publica se entrena al final, con toda la historia.

### Cómo se eligió

Se compararon 15 candidatos: un modelo lineal, un random forest y variantes del actual. Para no elegir con los mismos meses con los que se reporta el error, la comparación usó los 12 meses anteriores al backtesting.

| Candidato | MAPE |
| --- | --- |
| 1200 árboles en lugar de 600 | 3.15% |
| **El actual** | **3.18%** |
| Random forest | 3.64% |
| El actual, sin temperatura | 4.07% |
| Lineal | 4.88% |

Se quedó el actual, porque el mejor baja el error solo 0.03 puntos y tarda el doble en entrenar. La lección es que los ajustes casi no cambian el resultado, mientras que la temperatura quita casi un punto de error. La tabla completa está en el [ADR 0003](docs/adr/0003-modelo-y-baselines.md#comparación-de-modelos).

![Experimento demand-forecaster-search en MLflow](docs/img/experimentos.png)

### Cuándo se publica

Un modelo nuevo se rechaza si alguna región no mejora al menos 20% a la regla ingenua, o si su versión en ONNX difiere más de 0.1% de la original. Si pasa, se registra en MLflow (Azure ML) como `champion`, con el commit y la huella de los datos que lo produjeron:

![Modelo demand-forecaster, versión 1](docs/img/mlflow.png)

`make train` corre lo que haya cambiado y sube los resultados. Al llegar a `main`, `model.yml` repite las validaciones y lo registra. Los parámetros están en [`params.yaml`](params.yaml).

## Servir y desplegar

La API es FastAPI. Cada petición a `/predict/NYIS` lee las features de Redis, corre el modelo y guarda la predicción para medir su error al día siguiente:

![Predicción para NYIS en la documentación de la API](docs/img/api-docs.png)

El modelo se convierte a ONNX, un formato que se ejecuta sin scikit-learn, y viaja dentro de la imagen de la API. Código y modelo se despliegan y se revierten juntos.

Cada cambio de código en `main` sigue este camino:

1. Corren las pruebas y se construye la imagen.
2. El despliegue espera una aprobación humana en GitHub.
3. El workflow escribe la versión nueva en el repo. Argo CD la detecta y la aplica en el clúster.
4. Se comprueba que responda bien. Si falla, se revierte solo a la versión anterior.

![Workflow detenido hasta que se apruebe el environment aks](docs/img/aprobacion.png)

Todo lo que corre en el clúster está descrito en Git, en 13 aplicaciones que Argo CD mantiene sincronizadas:

![Aplicaciones en Argo CD](docs/img/argocd.png)

## Observabilidad

Un modelo puede fallar sin dar ningún error: solo empieza a predecir mal. Por eso se vigilan el servicio, los datos y el modelo.

| Alerta | Se dispara cuando |
| --- | --- |
| `FeaturesAtrasadas` | La última demanda usada tiene más de 3 horas, durante 15 minutos |
| `LatenciaAlta` | El p95 de `/predict` pasa de 50 ms durante 5 minutos |
| `DriftDelModelo` | El MAPE de 24 horas de una región pasa del doble que en el backtesting, con al menos 12 horas medidas |
| `DriftDeFeatures` | Más de la mitad de las features de una región tienen drift (aviso) |

El dashboard reúne todo. La captura es del 14 de diciembre de 2026, con una alerta de drift activa en Nueva York; el error real sale vacío porque necesita predicciones de 24 horas antes.

![Dashboard de Grafana con el estado, la antigüedad de las features y el drift por región](docs/img/dashboard.png)

### Drift: cuando los datos ya no se parecen

Hay *drift* cuando las features de hoy son muy distintas de las que el modelo conoció. No significa que el modelo esté mal, pero avisa que está en terreno nuevo. Evidently lo mide cada día y en cada encendido: compara las últimas 24 horas publicadas con las mismas semanas del año anterior, para no confundir un cambio de estación con un problema.

La primera medición con datos del clúster encontró un caso real. En Nueva York cambiaron 5 de 9 features: el pronóstico promedio era de 15 °C, contra 0 °C en las mismas semanas de 2025, y la demanda media de 24 horas era 14% menor.

![Reporte de drift de NYIS: 5 de 9 columnas cambiaron](docs/img/drift.png)

El umbral es una distancia de Wasserstein de 1.5 desviaciones estándar. En un año de datos buenos daría avisos falsos cerca del 6% de los días, y detecta 91% de los días con la demanda inflada 30%.

### Seguir una petición

La API y los jobs escriben logs en JSON con un `trace_id`. En Grafana, ese número lleva del log a la traza, que muestra cuánto tardó cada paso:

![Un log en Loki junto a su traza en Tempo](docs/img/log-a-traza.png)

![Traza de /predict: Redis y la inferencia, 4.35 ms en total](docs/img/traza-predict.png)

### Probar que las alertas funcionan

Las alertas y el dashboard son código (`k8s/apps/observability`), y `k8s/validate.sh` prueba cada alerta con series inventadas. La de frescura también se probó en el clúster, pausando el job:

![Alerta de frescura disparada en las 5 regiones](docs/img/alerta-frescura.png)

Las métricas del job pasan por Redis y las publica la API, porque el pod del job ya no existe cuando Prometheus lee.

## Limitaciones

- **El error real y el drift necesitan horas de uso.** Una predicción se compara 24 horas después, y el drift pide 12 horas de features en los últimos 7 días. Con un clúster que se enciende por ratos, esos paneles suelen estar vacíos. El drift ya se midió con datos del AKS; el error real solo se ha probado en local, con predicciones simuladas.
- **El modelo no le gana siempre a la EIA.** En ERCO, MISO y NYIS el pronóstico oficial es mejor.
- **Solo 5 regiones, con una temperatura por región.** No usa viento, sol ni precios.
- **Redis tiene una sola réplica.** Si se cae, `/predict` responde 503 hasta que vuelve.
- **Las alertas se ven en Grafana y Alertmanager, pero no avisan por correo ni chat.**
- **El certificado es autofirmado** y el navegador avisa al entrar.
- **El reentrenamiento se lanza a mano.** Una alerta de drift no lo dispara.

## Correrlo en local

Hace falta [uv](https://docs.astral.sh/uv/), Docker y una [API key de la EIA](https://www.eia.gov/opendata/register.php) (gratuita).

```bash
cp .env.example .env   # y pon tu EIA_API_KEY
make job               # inicia Redis y corre el job
docker exec grid-redis redis-cli HGETALL features:region:ERCO
```

Para ver la API y el drift: `make api` y `make drift`, que bajan de MLflow el modelo `champion` y necesitan acceso al workspace de Azure ML.

Para repetir el entrenamiento: `UV_ENV_FILE=.env dvc repro`. `make` muestra todos los comandos, también los que encienden y apagan el AKS.

## Pruebas

```bash
make test                            # todo; la integración levanta un Redis con Docker
uv run pytest -m "not integration"   # solo unitarias
make test-infra                      # infraestructura, con Azure simulado, y tflint
```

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

El estado vive en Azure Storage, con un contenedor por módulo y sin llaves de acceso. `infra/bootstrap-state.sh` crea ese storage una sola vez. GitHub Actions aplica `base` en cada push; el AKS se enciende y se apaga a mano con el workflow `tofu-aks`, que además lo destruye una vez al día por si quedó encendido (GitHub suele correrlo con horas de atraso); `ci-credentials` se aplica a mano. Con el clúster encendido, `infra/bootstrap-cluster.sh` instala Argo CD y le entrega `k8s/platform`. También crea los Secrets de las apps con los valores de `.env` (`infra/load-secrets.sh`).

Cada módulo lee sus valores de un `terraform.tfvars` que Git ignora, no de variables de la terminal:

```bash
cd infra/terraform/base
cp terraform.tfvars.example terraform.tfvars   # el archivo dice con qué comando sacar cada valor
tofu init
tofu plan
```

En GitHub Actions los mismos valores salen de las variables del repo.
