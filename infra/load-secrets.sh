#!/usr/bin/env bash
# Crea en el clúster activo los Secrets de las apps, con los valores de .env.
# Una variable de entorno con el mismo nombre tiene prioridad: así lo usará GitHub Actions.
# Se puede correr varias veces; para cambiar un valor, edita .env y vuelve a correrlo.
set -euo pipefail

env_file="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.env"

value() {
  local result="${!1:-}"
  if [[ -z "$result" && -f "$env_file" ]]; then
    result="$(sed -n "s/^$1=//p" "$env_file" | tail -n 1)"
  fi
  if [[ -z "$result" ]]; then
    echo "Falta $1: ponlo en .env (ver .env.example)" >&2
    return 1
  fi
  printf '%s' "$result"
}

# Lee "llave=valor" de la entrada estándar, para que los valores no aparezcan en la lista de procesos.
apply_secret() {
  kubectl create namespace "$1" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  kubectl -n "$1" create secret generic "$2" --from-env-file=/dev/stdin --dry-run=client -o yaml |
    kubectl apply --server-side --force-conflicts -f -
}

# Primero se leen todos: si falta uno, no se crea ninguno.
eia_api_key="$(value EIA_API_KEY)"
redis_password="$(value REDIS_PASSWORD)"
grafana_password="$(value GRAFANA_ADMIN_PASSWORD)"

printf 'EIA_API_KEY=%s\n' "$eia_api_key" | apply_secret apps feature-job
printf 'REDIS_PASSWORD=%s\n' "$redis_password" | apply_secret apps redis
printf 'admin-user=admin\nadmin-password=%s\n' "$grafana_password" | apply_secret monitoring grafana-admin
