# Identidad con la que el feature-job escribe Parquet. La credencial federada la agrega
# aks-ephemeral, porque el emisor OIDC cambia en cada encendido.
resource "azurerm_user_assigned_identity" "feature_job" {
  name                = "id-gridforecast-feature-job-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

# Solo su contenedor: no puede tocar la historia ni los modelos de DVC.
resource "azurerm_role_assignment" "feature_job_offline" {
  scope                = azurerm_storage_container.data["offline"].id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.feature_job.principal_id
  principal_type       = "ServicePrincipal"
}
