locals {
  region_short = { westcentralus = "wcus" }[var.location]

  tags = {
    project     = "grid-forecast"
    environment = var.environment
    managed_by  = "opentofu"
    owner       = "jose-luis"
  }
}

resource "azurerm_resource_group" "main" {
  name     = "rg-gridforecast-${var.environment}-${local.region_short}"
  location = var.location
  tags     = local.tags
}

# ---------- Datos: historia y modelos de DVC, y almacén offline de features ----------

resource "azurerm_storage_account" "data" {
  name                     = "stgridforecast${var.environment}${local.region_short}"
  resource_group_name      = azurerm_resource_group.main.name
  location                 = azurerm_resource_group.main.location
  account_kind             = "StorageV2"
  account_tier             = "Standard"
  account_replication_type = "LRS"
  is_hns_enabled           = true

  # Solo se entra con identidades de Entra ID: no hay llaves que filtrar ni rotar.
  shared_access_key_enabled       = false
  default_to_oauth_authentication = true
  min_tls_version                 = "TLS1_2"
  https_traffic_only_enabled      = true
  allow_nested_items_to_be_public = false

  tags = local.tags

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_storage_container" "data" {
  for_each = toset(["dvc", "offline"])

  name                  = each.key
  storage_account_id    = azurerm_storage_account.data.id
  container_access_type = "private"

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_role_assignment" "data_admin_blob" {
  scope                = azurerm_storage_account.data.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = var.data_admin_object_id
  principal_type       = "User"
}
