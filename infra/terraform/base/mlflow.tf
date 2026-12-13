# Azure ML se usa solo como servidor de MLflow (runs y Model Registry): sin cómputo ni endpoints.
# El workspace es gratis; se paga solo el storage de los artefactos.

data "azurerm_client_config" "current" {}

# Azure ML no acepta un storage con HNS, así que no puede usar el de datos.
resource "azurerm_storage_account" "ml" {
  name                     = "stgridforecastml${var.environment}${local.region_short}"
  resource_group_name      = azurerm_resource_group.main.name
  location                 = azurerm_resource_group.main.location
  account_kind             = "StorageV2"
  account_tier             = "Standard"
  account_replication_type = "LRS"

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

# Lo exige el workspace; nosotros no guardamos nada aquí.
resource "azurerm_key_vault" "ml" {
  name                       = "kv-gridforecast-ml-${var.environment}"
  resource_group_name        = azurerm_resource_group.main.name
  location                   = azurerm_resource_group.main.location
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  soft_delete_retention_days = 7
  tags                       = local.tags

  lifecycle {
    prevent_destroy = true
  }
}

# El workspace exige Application Insights, que no existe en West Central US.
resource "azurerm_log_analytics_workspace" "ml" {
  name                = "log-gridforecast-ml-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  location            = "westus2"
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 0.1 # no esperamos datos; es un tope de gasto
  tags                = local.tags
}

resource "azurerm_application_insights" "ml" {
  name                = "appi-gridforecast-ml-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_log_analytics_workspace.ml.location
  workspace_id        = azurerm_log_analytics_workspace.ml.id
  application_type    = "web"
  tags                = local.tags
}

# Con la identidad automática, Azure intenta asignarle roles que GitHub no puede repartir.
resource "azurerm_user_assigned_identity" "ml" {
  name                = "id-gridforecast-ml-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "ml_workspace" {
  for_each = {
    key_vault = azurerm_key_vault.ml.id
    storage   = azurerm_storage_account.ml.id
    insights  = azurerm_application_insights.ml.id
  }

  scope                = each.value
  role_definition_name = "Grid Forecast ML Workspace" # lo define ci-credentials
  principal_id         = azurerm_user_assigned_identity.ml.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "ml_workspace_blob" {
  scope                = azurerm_storage_account.ml.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.ml.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_machine_learning_workspace" "main" {
  name                          = "mlw-gridforecast-${var.environment}"
  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  application_insights_id       = azurerm_application_insights.ml.id
  key_vault_id                  = azurerm_key_vault.ml.id
  storage_account_id            = azurerm_storage_account.ml.id
  storage_account_access_type   = "Identity" # el storage no acepta llaves
  public_network_access_enabled = true       # GitHub Actions entra por internet, con Entra ID
  tags                          = local.tags

  primary_user_assigned_identity = azurerm_user_assigned_identity.ml.id

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ml.id]
  }

  depends_on = [
    azurerm_role_assignment.ml_workspace,
    azurerm_role_assignment.ml_workspace_blob,
  ]

  # Aquí viven los runs y el Model Registry.
  lifecycle {
    prevent_destroy = true
  }
}

# Para subir y bajar artefactos desde tu máquina.
resource "azurerm_role_assignment" "data_admin_ml_blob" {
  scope                = azurerm_storage_account.ml.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = var.data_admin_object_id
  principal_type       = "User"
}
