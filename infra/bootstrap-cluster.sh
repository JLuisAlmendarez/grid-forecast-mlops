#!/usr/bin/env bash
# Deja listo un clúster recién creado: instala Argo CD y le entrega k8s/platform.
# Se puede correr varias veces. Requiere az, tofu, kubectl y helm, y sesión en Azure.
set -euo pipefail

ARGOCD_CHART_VERSION="10.20.9"

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
base="$repo/infra/terraform/base"
aks="$repo/infra/terraform/aks-ephemeral"

openbao="$(tofu -chdir="$base" output -json openbao)"
value() { python3 -c 'import json, sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" <<<"$openbao"; }

az aks get-credentials --only-show-errors --overwrite-existing \
  --resource-group "$(tofu -chdir="$aks" output -raw resource_group_name)" \
  --name "$(tofu -chdir="$aks" output -raw cluster_name)"

"$repo/infra/load-secrets.sh"

kubectl create namespace openbao --dry-run=client -o yaml | kubectl apply -f -

# No son secretos, pero identifican la cuenta y el repositorio es público.
kubectl -n openbao create secret generic openbao-azure \
  --from-literal=client_id="$(value client_id)" \
  --from-literal=tenant_id="$(az account show --query tenantId -o tsv)" \
  --from-literal=key_vault="$(value key_vault)" \
  --from-literal=unseal_key="$(value unseal_key)" \
  --dry-run=client -o yaml | kubectl apply -f -

# Retain: borrar el volumen en Kubernetes nunca borra el disco.
kubectl apply -f - <<YAML
apiVersion: v1
kind: PersistentVolume
metadata:
  name: openbao-data
spec:
  capacity:
    storage: 4Gi
  accessModes: [ReadWriteOnce]
  persistentVolumeReclaimPolicy: Retain
  storageClassName: openbao-static
  claimRef:
    namespace: openbao
    name: data-openbao-0
  csi:
    driver: disk.csi.azure.com
    volumeHandle: $(value disk_id)
    fsType: ext4
YAML

helm upgrade --install argocd argo-cd --repo https://argoproj.github.io/argo-helm \
  --version "$ARGOCD_CHART_VERSION" --namespace argocd --create-namespace \
  --values "$repo/k8s/local/argocd-values.yaml" --wait --timeout 5m >/dev/null

kubectl apply -f "$repo/k8s/platform/root-app.yaml"
