#!/usr/bin/env bash
# Valida todos los manifiestos contra los esquemas de Kubernetes, Argo CD y Gateway API.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

{
  for app in apps/*/; do
    kubectl kustomize "$app"
    echo "---"
  done
  for file in bootstrap/root-app.yaml platform/*.yaml platform/gateway/*.yaml; do
    cat "$file"
    echo "---"
  done
} | docker run --rm -i ghcr.io/yannh/kubeconform:v0.8.0 -strict -summary -kubernetes-version 1.36.0 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'
