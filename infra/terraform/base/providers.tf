provider "azurerm" {
  # En local sale de terraform.tfvars; en CI queda en null y el provider usa ARM_SUBSCRIPTION_ID.
  subscription_id = var.subscription_id

  # El storage no acepta access keys.
  storage_use_azuread = true

  features {}
  resource_providers_to_register = [
    "Microsoft.ContainerService",        # AKS
    "Microsoft.KeyVault",                # auto-unseal de OpenBao
    "Microsoft.MachineLearningServices", # MLflow
    "Microsoft.Insights",                # lo exige Azure ML
    "Microsoft.OperationalInsights",     # donde Insights guarda sus datos
  ]
}

provider "azapi" {
  subscription_id = var.subscription_id
}
