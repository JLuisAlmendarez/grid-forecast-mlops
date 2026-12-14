#!/usr/bin/env bash
# Espera a que Argo CD aplique un commit y prueba la aplicación. Falla si algo no queda bien.
# Uso: infra/verify-deploy.sh <feature-job|api|drift> <commit> <tag>
# Sin commit (el tag ya era ese) solo prueba. Requiere kubectl conectado al AKS y el historial de Git.
set -euo pipefail

app="$1" commit="$2" tag="$3"
host="https://gridforecast-dev.westcentralus.cloudapp.azure.com"

# Imprime "listo", "falló: motivo" o "espera".
state() {
  local json revision
  json="$(kubectl -n argocd get application "$app" -o json)"
  revision="$(jq -r '.status.operationState.syncResult.revision // empty' <<<"$json")"
  # La operación debe incluir este commit; puede haber otros encima.
  if [[ -z "$revision" ]] || ! { git merge-base --is-ancestor "$commit" "$revision" 2>/dev/null ||
    { git fetch -q origin main && git merge-base --is-ancestor "$commit" "$revision" 2>/dev/null; }; }; then
    echo "espera"
    return
  fi
  jq -r '
    .status as $s
    | if ($s.operationState.phase | IN("Failed", "Error")) then "falló: \($s.operationState.message)"
      elif $s.health.status == "Degraded" then "falló: la versión nueva no quedó sana"
      elif $s.operationState.phase == "Succeeded" and $s.sync.status == "Synced"
        and $s.health.status == "Healthy" then "listo"
      else "espera" end' <<<"$json"
}

if [[ -n "$commit" ]]; then
  # Sin esto, Argo CD revisa Git cada 3 minutos.
  kubectl -n argocd annotate application "$app" argocd.argoproj.io/refresh=normal --overwrite >/dev/null
  result="espera" failures=0
  for _ in {1..84}; do # 7 minutos
    result="$(state)"
    case "$result" in
      listo) break ;;
      espera) failures=0 ;;
      *) # tres veces seguidas: mientras cambia de versión puede marcar una falla un momento
        failures=$((failures + 1))
        [[ "$failures" -lt 3 ]] || break
        ;;
    esac
    sleep 5
  done
  [[ "$result" == "listo" ]] || { echo "Argo CD: $result" >&2; exit 1; }
  echo "Argo CD aplicó ${commit:0:7}"
fi

[[ "$app" == "api" ]] || exit 0

# Smoke test desde internet. El certificado es autofirmado, por eso -k.
expected="${tag##*-}"
smoke() {
  local path version
  for path in /health /predict/ERCO; do
    version="$(curl -sSk --fail --max-time 10 "$host$path" | jq -r .model_version)" || return 1
    [[ "$version" == "$expected" ]] || { echo "$path responde con $version, no con $expected" >&2; return 1; }
    echo "$path responde con $version"
  done
}
for attempt in {1..6}; do # una falla pasajera no debe revertir
  smoke && exit 0
  echo "Intento $attempt falló" >&2
  sleep 10
done
exit 1
