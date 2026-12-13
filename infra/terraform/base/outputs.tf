output "storage_account_name" {
  description = "Storage de los datos (remote de DVC y almacén offline)."
  value       = azurerm_storage_account.data.name
}
