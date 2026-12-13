# ADR 0001: GitHub Actions entra a Azure con OIDC

- **Estado:** aceptado
- **Fecha:** 2026-12-13

## Contexto

GitHub Actions crea y destruye la infraestructura, así que necesita permisos amplios en la suscripción. Lo habitual es guardar en GitHub la contraseña de un service principal, pero esa contraseña vence, hay que rotarla y, si se filtra, sirve desde cualquier lugar. El repositorio es público.

## Decisión

GitHub entra con una identidad administrada y credenciales federadas. En cada corrida pide un token firmado por GitHub, y Azure lo acepta solo si viene de este repositorio y de `main` o de un pull request. No hay contraseña que guardar.

- La identidad se define en `infra/terraform/ci-credentials`, que se aplica a mano: el CI no puede cambiar sus propios permisos desde ese módulo.
- Tiene Contributor en la suscripción. Solo puede asignar los roles de una lista, para que no pueda darse a sí misma otros más amplios.
- Solo lee y escribe el estado de los módulos que aplica: `base` y `aks-ephemeral`.
- El mismo criterio vale para los datos: los storage no aceptan llaves de acceso, y los pods usarán Workload Identity.

## Alternativas

- **Contraseña de un service principal como secret de GitHub:** más simple, pero es justo lo que se quiere evitar.
- **Aplicar todo desde la máquina local:** no deja historial ni permite apagar el clúster cada noche.

## Consecuencias

- No hay credenciales de Azure que rotar ni que se puedan filtrar.
- Quien pueda escribir en `main` o abrir un pull request desde este repositorio obtiene esos permisos. Hoy es una sola persona; con más gente habría que separar una identidad de solo lectura para los pull requests.
- Agregar un rol nuevo requiere cambiar la lista y aplicar `ci-credentials` a mano.
- Los secretos de las aplicaciones (la API key de la EIA y las contraseñas de Redis y Grafana) son otra cosa: viven en `.env` y en los secrets de GitHub.
