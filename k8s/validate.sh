#!/usr/bin/env bash
# Valida todos los manifiestos contra los esquemas de Kubernetes, Argo CD y Gateway API.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

# Las alertas se disparan cuando deben. Prometheus no lee un PrometheusRule: promtool usa su spec.
rules="$(mktemp -d)"
trap 'rm -rf "$rules"' EXIT
sed -n '/^spec:/,$p' apps/observability/alerts.yaml | sed '1d; s/^  //' >"$rules/alerts.rules.yaml"
cp apps/observability/alerts.test.yaml "$rules/"
chmod -R a+rX "$rules"
docker run --rm -v "$rules:/rules:ro" -w /rules --entrypoint promtool prom/prometheus:v3.16.0 \
  test rules alerts.test.yaml

{
  for app in apps/*/ load-test/; do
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
