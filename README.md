# grid-forecast-mlops

Un feature store pequeño para pronosticar la demanda eléctrica de 5 regiones de EE. UU. con 24 horas de anticipación, con datos que llegan cada hora.

**Estado:** el cálculo de features y el `feature-job` funcionan en local. Faltan el despliegue en AKS, el modelo, la API y la observabilidad de la aplicación.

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
docker run -d --name grid-redis -p 6379:6379 redis:8-alpine
uv run --env-file .env feature-job
docker exec grid-redis redis-cli HGETALL features:region:ERCO
```

La historia para entrenar (desde marzo de 2021) se descarga con `uv run --env-file .env download-history`.

## Pruebas

```bash
uv run pytest                        # todo; la integración levanta un Redis con Docker
uv run pytest -m "not integration"   # solo unitarias
uv run pyright && uv run ruff check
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
| `infra/terraform/azure` | Resource group, storage y permisos de datos |
| `infra/terraform/ci-credentials` | Identidad de GitHub Actions en Azure, sin secretos (OIDC) |
| `k8s/local` | Argo CD y observabilidad en kind |

## Infraestructura con OpenTofu

El estado vive en Azure Storage, con un contenedor por módulo y sin llaves de acceso. `infra/bootstrap-state.sh` crea ese storage una sola vez. GitHub Actions aplica `azure`; `ci-credentials` se aplica a mano.

Cada módulo lee sus valores de un `terraform.tfvars` que Git ignora, no de variables de la terminal:

```bash
cd infra/terraform/azure
cp terraform.tfvars.example terraform.tfvars   # el archivo dice con qué comando sacar cada valor
tofu init
tofu plan
```

En GitHub Actions los mismos valores salen de las variables del repo.
