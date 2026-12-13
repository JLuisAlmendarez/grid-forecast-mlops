# ADR 0002: el clúster se crea para usarlo y se destruye

- **Estado:** aceptado
- **Fecha:** 2026-12-13

## Contexto

El proyecto es un portafolio en desarrollo, con un presupuesto de 10 USD al mes. Un AKS con 2 nodos pequeños, disco, IP pública y load balancer cuesta unos 0.26 USD por hora: cerca de 190 USD al mes si se queda encendido. Solo hace falta mientras se prueba o se muestra.

## Decisión

La infraestructura se divide en dos según su vida:

- **`base`, permanente:** los datos, el registro de modelos en Azure ML y los permisos. Cuesta centavos y lo que guarda datos lleva `prevent_destroy`.
- **`aks-ephemeral`, temporal:** el clúster, en su propio grupo de recursos. No guarda nada que no se pueda perder.

El workflow `tofu-aks` lo enciende a mano y lo destruye a mano o cada noche a las 07:00 UTC. Un push a `main` nunca lo enciende. Al encenderlo, Argo CD instala todo lo que hay en `k8s/platform`, sin pasos a mano.

## Alternativas

- **Dejarlo encendido:** rebasa el presupuesto en menos de 2 días.
- **Detenerlo con `az aks stop`:** arranca con lo que tenía, pero sigue cobrando discos e IP, y deja de probar que todo se puede reconstruir desde Git.
- **Un clúster local:** es gratis, pero no muestra identidad, red ni costos de una nube real.

## Consecuencias

- Solo se paga lo que se usa, y cada encendido prueba que la plataforma completa se reconstruye desde el repositorio.
- Encenderlo tarda unos 8 minutos y apagarlo unos 6.
- Los logs, métricas y trazas se pierden en cada apagado. Para documentar el proyecto hay que guardar capturas antes.
- Redis arranca vacío. Por eso el `feature-job` descarga siempre los 8 días que necesita y la primera corrida lo llena.
- El emisor OIDC del clúster cambia en cada encendido, así que las credenciales federadas de los pods se crean junto con él.
- El certificado del Gateway es autofirmado: Let's Encrypt limita cuántas veces se emite el mismo.
