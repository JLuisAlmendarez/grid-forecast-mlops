# ADR 0004: MLflow sobre un workspace de Azure ML

- **Estado:** aceptado
- **Fecha:** 2026-12-13

## Contexto

Cada predicción debe poder rastrearse hasta el entrenamiento, el commit y los datos que la produjeron. Eso pide un registro de modelos que siga existiendo cuando el clúster se destruye cada noche (ver [ADR 0002](0002-cluster-efimero.md)).

## Decisión

Un workspace de Azure ML se usa solo como servidor de MLflow. El entrenamiento corre con DVC, en la máquina local o en GitHub Actions; el registro lo hace GitHub Actions, que entra con OIDC. No se usa el cómputo ni los endpoints de Azure ML.

- DVC dice qué datos y qué código produjeron un modelo. MLflow guarda sus métricas y decide cuál se despliega.
- El modelo desplegado es el que señala la etiqueta `champion` de `demand-forecaster`. Se cambia al final del registro, así que un registro a medias no afecta al modelo en uso.
- Si el modelo no cambió, no se crea otra versión.

## Alternativas

- **MLflow en el AKS:** se perdería cada noche, o necesitaría una base de datos encendida todo el mes.
- **Databricks:** es lo que usaba el proyecto anterior; es demasiado para guardar runs y modelos.
- **Archivos en el storage:** sin comparación entre corridas ni versiones.

## Consecuencias

- No hay servidor que operar, y el costo es casi solo el almacenamiento.
- Azure ML no soporta los alias de MLflow, que serían lo natural para `champion`; por eso se usa una etiqueta.
- `azureml-mlflow` limita la versión de MLflow y la de otras librerías, así que las actualizaciones dependen de ese paquete.
- El workspace obliga a tener un Key Vault, un Application Insights y un storage propio, aunque casi no se usen.
