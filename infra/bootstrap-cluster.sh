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

helm upgrade --install argocd argo-cd --repo https://argoproj.github.io/argo-helm \
  --version "$ARGOCD_CHART_VERSION" --namespace argocd --create-namespace \
  --values "$repo/k8s/local/argocd-values.yaml" --wait --timeout 5m >/dev/null

kubectl apply -f "$repo/k8s/platform/root-app.yaml"
