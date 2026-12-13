#!/usr/bin/env bash
# Deja listo un clúster recién creado: instala Argo CD y le entrega k8s/platform.
# Se puede correr varias veces. Requiere az, tofu, kubectl y helm, y sesión en Azure.
set -euo pipefail

ARGOCD_CHART_VERSION="10.20.9"

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
aks="$repo/infra/terraform/aks-ephemeral"

az aks get-credentials --only-show-errors --overwrite-existing \
  --resource-group "$(tofu -chdir="$aks" output -raw resource_group_name)" \
  --name "$(tofu -chdir="$aks" output -raw cluster_name)"

"$repo/infra/load-secrets.sh"

# No es un secreto, pero identifica la cuenta y el repositorio es público.
kubectl -n apps create configmap feature-job-azure --dry-run=client -o yaml \
  --from-literal=client_id="$(az identity show --resource-group rg-gridforecast-dev-wcus \
    --name id-gridforecast-feature-job-dev --query clientId -o tsv)" | kubectl apply -f -

# Certificado autofirmado para el Gateway: cifra la contraseña de Grafana, aunque el navegador avise.
# Let's Encrypt limita cuántas veces se puede pedir el mismo, y este clúster se crea casi a diario.
host="gridforecast-dev.westcentralus.cloudapp.azure.com"
kubectl create namespace gateway --dry-run=client -o yaml | kubectl apply -f -
if ! kubectl -n gateway get secret gateway-tls >/dev/null 2>&1; then
  certs="$(mktemp -d)"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 \
    -subj "/CN=gridforecast-dev" -addext "subjectAltName=DNS:$host" \
    -keyout "$certs/tls.key" -out "$certs/tls.crt" 2>/dev/null
  kubectl -n gateway create secret tls gateway-tls --cert="$certs/tls.crt" --key="$certs/tls.key"
fi

helm upgrade --install argocd argo-cd --repo https://argoproj.github.io/argo-helm \
  --version "$ARGOCD_CHART_VERSION" --namespace argocd --create-namespace \
  --values "$repo/k8s/bootstrap/argocd-values.yaml" --wait --timeout 5m >/dev/null

kubectl apply -f "$repo/k8s/bootstrap/root-app.yaml"

# Termina cuando todo está sano, para que "up" en verde signifique que se puede usar.
echo "Esperando a que Argo CD instale todo..."
count_ready() {
  kubectl -n argocd get applications -o json | python3 -c '
import json, sys
def ready(app):
    status = app.get("status", {})
    return (
        status.get("health", {}).get("status") == "Healthy"
        and status.get("sync", {}).get("status") == "Synced"
        # Incluye los hooks: la primera corrida del feature-job debe terminar bien.
        and status.get("operationState", {}).get("phase") == "Succeeded"
    )
print(sum(ready(app) for app in json.load(sys.stdin)["items"]))'
}
expected="$(grep -l '^kind: Application$' "$repo"/k8s/platform/*.yaml "$repo"/k8s/bootstrap/*.yaml | wc -l)"
ready=0
for _ in {1..90}; do
  ready="$(count_ready)"
  [[ "$ready" -ge "$expected" ]] && break
  sleep 10
done
kubectl -n argocd get applications
if [[ "$ready" -lt "$expected" ]]; then
  echo "Solo $ready de $expected aplicaciones quedaron sanas" >&2
  exit 1
fi
