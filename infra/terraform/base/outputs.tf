output "storage_account_name" {
  description = "Storage de los datos (remote de DVC y almacén offline)."
  value       = azurerm_storage_account.data.name
}

output "ml_workspace_name" {
  description = "Workspace de Azure ML que hace de servidor de MLflow."
  value       = azurerm_machine_learning_workspace.main.name
}
