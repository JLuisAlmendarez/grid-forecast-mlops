output "resource_group_name" {
  description = "Grupo de recursos del clúster."
  value       = azurerm_resource_group.aks.name
}

output "cluster_name" {
  description = "Nombre del clúster, para az aks get-credentials."
  value       = azurerm_kubernetes_cluster.main.name
}

output "oidc_issuer_url" {
  description = "Emisor OIDC del clúster. Cambia en cada encendido."
  value       = azurerm_kubernetes_cluster.main.oidc_issuer_url
}
