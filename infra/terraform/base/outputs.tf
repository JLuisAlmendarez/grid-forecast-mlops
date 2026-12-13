output "storage_account_name" {
  description = "Storage de los datos (remote de DVC y almacén offline)."
  value       = azurerm_storage_account.data.name
}

output "openbao" {
  description = "Lo que necesita el despliegue de OpenBao en el clúster."
  value = {
    client_id  = azurerm_user_assigned_identity.openbao.client_id
    disk_id    = azurerm_managed_disk.openbao.id
    key_vault  = azurerm_key_vault.main.name
    unseal_key = azapi_resource.unseal_key.name
  }
}

output "ml_workspace_name" {
  description = "Workspace de Azure ML que hace de servidor de MLflow."
  value       = azurerm_machine_learning_workspace.main.name
}
