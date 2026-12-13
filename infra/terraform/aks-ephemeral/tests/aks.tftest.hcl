# Corre sin credenciales ni recursos reales: Azure está simulado y solo se revisa el plan.
mock_provider "azurerm" {
  mock_data "azurerm_user_assigned_identity" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-prueba"
    }
  }
}

run "costo_acotado" {
  command = plan

  assert {
    condition     = azurerm_kubernetes_cluster.main.sku_tier == "Free"
    error_message = "El control plane debe ser gratis."
  }

  assert {
    condition = (
      azurerm_kubernetes_cluster.main.default_node_pool[0].node_count == 2 &&
      azurerm_kubernetes_cluster.main.default_node_pool[0].vm_size == "Standard_D2as_v6" &&
      azurerm_kubernetes_cluster.main.node_provisioning_profile[0].mode == "Manual"
    )
    error_message = "Deben ser 2 nodos D2as_v6 y Azure no debe agregar más por su cuenta."
  }
}

run "pods_sin_llaves" {
  command = plan

  assert {
    condition     = azurerm_kubernetes_cluster.main.oidc_issuer_enabled && azurerm_kubernetes_cluster.main.workload_identity_enabled
    error_message = "Los pods entran a Azure con Workload Identity, que necesita el emisor OIDC."
  }

  assert {
    condition     = azurerm_federated_identity_credential.feature_job.subject == "system:serviceaccount:apps:feature-job"
    error_message = "Solo el ServiceAccount del feature-job debe poder usar su identidad."
  }
}

# El workflow tofu-aks busca los grupos que empiezan así para comprobar que no quedó nada encendido.
run "grupos_que_el_workflow_vigila" {
  command = plan

  assert {
    condition = alltrue([
      for name in [azurerm_resource_group.aks.name, azurerm_kubernetes_cluster.main.node_resource_group] :
      startswith(name, "rg-gridforecast-aks-")
    ])
    error_message = "Si cambias el nombre de los grupos, cambia también la comprobación de tofu-aks.yml."
  }
}
