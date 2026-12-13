# Lo que GitHub Actions necesita para entrenar (model.yml): leer los datos y registrar el modelo.
data "azurerm_user_assigned_identity" "github" {
  name                = "id-supplychain-github" # la crea ci-credentials
  resource_group_name = "rg-supplychain-ci-eus2"
}

# Solo lectura: los datos nuevos los sube una persona con dvc push.
resource "azurerm_role_assignment" "github_data" {
  for_each = azurerm_storage_container.data # la historia de DVC y lo que publicó el feature-job

  scope                = each.value.id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = data.azurerm_user_assigned_identity.github.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "github_mlflow" {
  scope                = azurerm_machine_learning_workspace.main.id
  role_definition_name = "AzureML Data Scientist"
  principal_id         = data.azurerm_user_assigned_identity.github.principal_id
  principal_type       = "ServicePrincipal"
}

moved {
  from = azurerm_role_assignment.github_dvc
  to   = azurerm_role_assignment.github_data["dvc"]
}
