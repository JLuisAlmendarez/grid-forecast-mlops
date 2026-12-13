# ADR 0005: el modelo se sirve en ONNX, dentro de la imagen de la API

- **Estado:** aceptado
- **Fecha:** 2026-12-13

## Contexto

La API debe responder en menos de 50 ms y arrancar rápido en un clúster que se crea a diario. Un modelo guardado con `joblib` solo se puede leer con la misma versión de scikit-learn, y abrirlo puede ejecutar código.

## Decisión

El modelo se exporta a ONNX y la API lo corre con ONNX Runtime, sin scikit-learn. El archivo va dentro de la imagen: se baja del registro al construirla, no al arrancar.

- Antes de registrarlo se comparan las predicciones de scikit-learn y de ONNX en todo el backtesting. Si difieren más de 0.1%, no se publica.
- El archivo lleva la versión del modelo, la de las features y el orden de las columnas. La API los revisa al arrancar y, si no coinciden, no arranca: Kubernetes conserva la versión anterior.
- El tag de la imagen incluye el commit y la versión del modelo, como `41bef8c…-v1`.

## Alternativas

- **Servir con scikit-learn:** una dependencia más en producción y archivos atados a su versión.
- **Bajar el modelo al arrancar:** cada pod dependería de Azure ML para iniciar, y un mismo tag podría servir modelos distintos.
- **Endpoints de Azure ML:** cobran por hora y quitan del proyecto la parte que quiere mostrar.

## Consecuencias

- Volver a la versión anterior regresa código y modelo juntos, con un solo cambio de tag.
- Un modelo nuevo obliga a construir otra imagen, aunque el código no cambie.
- Las regiones van en columnas de 0 y 1, porque los árboles de ONNX no soportan las categorías de scikit-learn.
- La diferencia medida entre ambos es de 0.00002%, y el 95% de las respuestas tardó menos de 12 ms en una prueba local.
