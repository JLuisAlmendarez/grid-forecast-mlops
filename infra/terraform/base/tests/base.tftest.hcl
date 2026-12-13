# Corre sin credenciales ni recursos reales: Azure está simulado y solo se revisa el plan.
mock_provider "azurerm" {
  mock_data "azurerm_subscription" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000"
    }
  }
  mock_data "azurerm_client_config" {
    defaults = {
      tenant_id = "00000000-0000-0000-0000-000000000000"
    }
  }

  mock_data "azurerm_user_assigned_identity" {
    defaults = {
      principal_id = "00000000-0000-0000-0000-000000000000"
    }
  }

  # Los recursos que otros referencian necesitan un ID con la forma que Azure usa.
  mock_resource "azurerm_resource_group" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg"
    }
  }
  mock_resource "azurerm_storage_account" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/stprueba"
    }
  }
  mock_resource "azurerm_storage_container" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/stprueba/blobServices/default/containers/offline"
    }
  }
  mock_resource "azurerm_machine_learning_workspace" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.MachineLearningServices/workspaces/mlw-prueba"
    }
  }
  mock_resource "azurerm_key_vault" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.KeyVault/vaults/kv-prueba"
    }
  }
  mock_resource "azurerm_log_analytics_workspace" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/log-prueba"
    }
  }
  mock_resource "azurerm_application_insights" {
    defaults = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.Insights/components/appi-prueba"
    }
  }
  mock_resource "azurerm_user_assigned_identity" {
    defaults = {
      id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-prueba"
      principal_id = "00000000-0000-0000-0000-000000000000"
    }
  }
}

variables {
  data_admin_object_id = "00000000-0000-0000-0000-000000000000"
}

run "storage_sin_llaves_ni_acceso_publico" {
  command = plan

  assert {
    condition = alltrue([
      for account in [azurerm_storage_account.data, azurerm_storage_account.ml] :
      !account.shared_access_key_enabled && !account.allow_nested_items_to_be_public && account.min_tls_version == "TLS1_2"
    ])
    error_message = "Ningún storage debe aceptar llaves, blobs públicos ni TLS anterior a 1.2."
  }

  assert {
    condition     = alltrue([for container in azurerm_storage_container.data : container.container_access_type == "private"])
    error_message = "Los contenedores de datos deben ser privados."
  }
}

run "mlflow_compatible_con_azure_ml" {
  command = plan

  assert {
    condition     = azurerm_storage_account.data.is_hns_enabled && azurerm_storage_account.ml.is_hns_enabled != true
    error_message = "El storage de datos usa HNS; Azure ML no acepta HNS en el suyo."
  }

  assert {
    condition     = azurerm_machine_learning_workspace.main.storage_account_access_type == "Identity"
    error_message = "El workspace debe entrar a su storage con identidad, porque no acepta llaves."
  }
}

run "presupuesto_con_avisos" {
  command = plan

  assert {
    condition     = azurerm_consumption_budget_subscription.monthly.amount == 10
    error_message = "El presupuesto mensual acordado es de 10 USD."
  }

  assert {
    condition     = toset([for n in azurerm_consumption_budget_subscription.monthly.notification : n.threshold]) == toset([50, 80])
    error_message = "Debe avisar al 50% y al 80%."
  }
}

run "rechaza_un_entorno_desconocido" {
  command = plan

  variables {
    environment = "staging"
  }

  expect_failures = [var.environment]
}
