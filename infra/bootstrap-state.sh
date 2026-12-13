#!/usr/bin/env bash
# Crea el storage del estado de OpenTofu. Se corre una vez, a mano, con `az login`; repetirlo no
# cambia nada. No vive en OpenTofu porque guarda el estado de los propios módulos.
set -euo pipefail

group=rg-gridforecast-tfstate-eus2
account=stgridforecasttfstate
location=eastus2

az group create --name "$group" --location "$location" \
  --tags project=grid-forecast component=tfstate managed_by=script --output none

az storage account create --name "$account" --resource-group "$group" --location "$location" \
  --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 --https-only true \
  --allow-blob-public-access false --allow-shared-key-access false --output none

# Para recuperar un estado dañado o borrado.
az storage account blob-service-properties update --account-name "$account" \
  --resource-group "$group" --enable-versioning true \
  --enable-delete-retention true --delete-retention-days 30 \
  --enable-container-delete-retention true --container-delete-retention-days 30 --output none

# Un contenedor por módulo: la identidad de GitHub solo tiene acceso al de "base".
for container in base aks-ephemeral ci-credentials; do
  az storage container-rm create --name "$container" --storage-account "$account" \
    --resource-group "$group" --output none
done

az role assignment create --role "Storage Blob Data Contributor" \
  --assignee-object-id "$(az ad signed-in-user show --query id -o tsv)" \
  --assignee-principal-type User \
  --scope "$(az storage account show -n "$account" -g "$group" --query id -o tsv)" --output none
