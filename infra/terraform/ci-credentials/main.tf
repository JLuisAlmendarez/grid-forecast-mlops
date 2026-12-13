data "azurerm_subscription" "current" {}

locals {
  # Los únicos roles que GitHub puede asignar, uno por necesidad del plan.
  delegable_roles = {
    "Storage Blob Data Contributor"              = "ba92f5b4-2d11-453d-a403-e96b0029c9fe" # feature-job
    "Storage Blob Data Reader"                   = "2a2b9908-6ea1-4ae2-8e65-a410df84e7d1" # entrenamiento en CI
    "Key Vault Crypto User"                      = "12338af0-0e69-4776-bea7-57ae8d297424" # auto-unseal de OpenBao
    "AzureML Data Scientist"                     = "f6c7c914-8db3-469d-8ca1-694a8f32e121" # MLflow
    "Azure Kubernetes Service Cluster User Role" = "4abbcc35-e782-43d8-92c5-2d3f1bd2253f" # despliegue
  }
  delegable_role_ids = join(", ", concat(
    values(local.delegable_roles),
    [
      azurerm_role_definition.disk_attach.role_definition_id,
      azurerm_role_definition.ml_workspace.role_definition_id,
    ],
  ))

  github_repo = "JLuisAlmendarez@82072947/grid-forecast-mlops@1440189210"
  github_oidc = "https://token.actions.githubusercontent.com"

  tags = {
    project    = "supply-chain"
    component  = "ci-credentials"
    managed_by = "terraform"
    owner      = "jose-luis"
  }
}

# AKS solo necesita conectar el disco de OpenBao. La documentación pide Contributor sobre el grupo
# del disco; este rol permite lo mismo sin darle el resto.
resource "azurerm_role_definition" "disk_attach" {
  name        = "Grid Forecast Disk Attach"
  scope       = data.azurerm_subscription.current.id
  description = "Conectar y desconectar un disco administrado existente."

  permissions {
    actions = [
      "Microsoft.Compute/disks/read",
      "Microsoft.Compute/disks/write",
    ]
  }

  assignable_scopes = [data.azurerm_subscription.current.id]
}

# Lo que el workspace de Azure ML necesita de su Key Vault, su storage y su Application Insights.
# Microsoft pide Contributor y Key Vault Administrator; con este rol no puede usar llaves, así que
# GitHub puede asignarlo sin abrir una vía hacia la llave de OpenBao.
resource "azurerm_role_definition" "ml_workspace" {
  name        = "Grid Forecast ML Workspace"
  scope       = data.azurerm_subscription.current.id
  description = "Recursos de apoyo de un workspace de Azure ML."

  permissions {
    actions = [
      "Microsoft.Insights/components/read",
      "Microsoft.KeyVault/vaults/read",
      "Microsoft.KeyVault/vaults/accessPolicies/write",
      "Microsoft.Storage/storageAccounts/read",
      "Microsoft.Storage/storageAccounts/blobServices/containers/read",
      "Microsoft.Storage/storageAccounts/blobServices/containers/write",
      "Microsoft.Storage/storageAccounts/fileServices/shares/read",
      "Microsoft.Storage/storageAccounts/fileServices/shares/write",
    ]
    data_actions = ["Microsoft.KeyVault/vaults/secrets/*"]
  }

  assignable_scopes = [data.azurerm_subscription.current.id]
}

resource "azurerm_resource_group" "ci" {
  name     = "rg-supplychain-ci-eus2"
  location = var.location
  tags     = local.tags
}

resource "azurerm_user_assigned_identity" "github" {
  name                = "id-supplychain-github"
  location            = azurerm_resource_group.ci.location
  resource_group_name = azurerm_resource_group.ci.name
  tags                = local.tags

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_federated_identity_credential" "main_branch" {
  name                      = "github-main"
  user_assigned_identity_id = azurerm_user_assigned_identity.github.id
  issuer                    = local.github_oidc
  audience                  = ["api://AzureADTokenExchange"]
  subject                   = "repo:${local.github_repo}:ref:refs/heads/main"
}

resource "azurerm_federated_identity_credential" "pull_request" {
  name                      = "github-pull-request"
  user_assigned_identity_id = azurerm_user_assigned_identity.github.id
  issuer                    = local.github_oidc
  audience                  = ["api://AzureADTokenExchange"]
  subject                   = "repo:${local.github_repo}:pull_request"

  # Azure no permite crear dos credenciales en la misma identidad al mismo tiempo
  depends_on = [azurerm_federated_identity_credential.main_branch]
}

resource "azurerm_role_assignment" "github_contributor" {
  scope                = data.azurerm_subscription.current.id
  role_definition_name = "Contributor"
  principal_id         = azurerm_user_assigned_identity.github.principal_id
  principal_type       = "ServicePrincipal"
}

resource "azurerm_role_assignment" "github_rbac_admin" {
  scope                = data.azurerm_subscription.current.id
  role_definition_name = "Role Based Access Control Administrator"
  principal_id         = azurerm_user_assigned_identity.github.principal_id
  principal_type       = "ServicePrincipal"

  condition_version = "2.0"
  condition         = <<-EOT
    (
      (
        !(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})
      )
      OR
      (
        @Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${local.delegable_role_ids}}
      )
    )
    AND
    (
      (
        !(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})
      )
      OR
      (
        @Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {${local.delegable_role_ids}}
      )
    )
  EOT
}

# Estado de OpenTofu: solo el contenedor del módulo que aplica el CI, no el de este módulo.
resource "azurerm_role_assignment" "github_tfstate" {
  scope                = "${data.azurerm_subscription.current.id}/resourceGroups/rg-gridforecast-tfstate-eus2/providers/Microsoft.Storage/storageAccounts/stgridforecasttfstate/blobServices/default/containers/base"
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.github.principal_id
  principal_type       = "ServicePrincipal"
}
