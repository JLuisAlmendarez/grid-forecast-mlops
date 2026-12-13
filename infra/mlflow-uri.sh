#!/usr/bin/env bash
# Imprime la dirección del servidor de MLflow (el workspace de Azure ML). Requiere sesión en Azure.
set -euo pipefail

az resource show --resource-group rg-gridforecast-dev-wcus --name mlw-gridforecast-dev \
  --resource-type Microsoft.MachineLearningServices/workspaces \
  --query properties.mlFlowTrackingUri --output tsv
