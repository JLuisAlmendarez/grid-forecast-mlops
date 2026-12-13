# Lo que OpenBao necesita que sobreviva al clúster: su disco, la llave que lo abre y su identidad.

data "azurerm_client_config" "current" {}

# ---------- Llave de auto-unseal ----------

resource "azurerm_key_vault" "main" {
  name                       = "kv-gridforecast-${var.environment}-${local.region_short}"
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

# Con azapi la llave se crea por el plano de control, donde basta Contributor. El recurso de azurerm
# usa el plano de datos y obligaría a darle a GitHub permisos para usar las llaves.
resource "azapi_resource" "unseal_key" {
  type      = "Microsoft.KeyVault/vaults/keys@2023-07-01"
  name      = "openbao-unseal"
  parent_id = azurerm_key_vault.main.id

  body = {
    properties = {
      kty     = "RSA"
      keySize = 2048
      keyOps  = ["wrapKey", "unwrapKey", "encrypt", "decrypt"]
    }
  }

  # Sin esta llave, los secretos guardados en el disco no se pueden leer nunca más.
  lifecycle {
    prevent_destroy = true
  }
}

# La identidad federada la agrega aks-ephemeral: el emisor OIDC cambia en cada encendido.
resource "azurerm_user_assigned_identity" "openbao" {
  name                = "id-gridforecast-openbao-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "openbao_unseal" {
  scope                = azapi_resource.unseal_key.id
  role_definition_name = "Key Vault Crypto User"
  principal_id         = azurerm_user_assigned_identity.openbao.principal_id
  principal_type       = "ServicePrincipal"
}

# ---------- Disco con el estado (raft) ----------

resource "azurerm_managed_disk" "openbao" {
  name                          = "disk-gridforecast-openbao-${var.environment}"
  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  storage_account_type          = "StandardSSD_LRS"
  create_option                 = "Empty"
  disk_size_gb                  = 4
  public_network_access_enabled = false
  network_access_policy         = "DenyAll" # no se puede exportar; conectarlo a un nodo sí
  tags                          = local.tags

  lifecycle {
    prevent_destroy = true
  }
}

# Identidad del plano de control de AKS. Vive aquí para que el permiso sobre el disco no dependa
# de un clúster que se destruye cada noche.
resource "azurerm_user_assigned_identity" "aks" {
  name                = "id-gridforecast-aks-${var.environment}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "aks_openbao_disk" {
  scope                = azurerm_managed_disk.openbao.id
  role_definition_name = "Grid Forecast Disk Attach" # lo define ci-credentials
  principal_id         = azurerm_user_assigned_identity.aks.principal_id
  principal_type       = "ServicePrincipal"
}
