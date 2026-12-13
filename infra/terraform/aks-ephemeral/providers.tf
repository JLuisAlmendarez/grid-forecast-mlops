provider "azurerm" {
  # En local sale de terraform.tfvars; en CI queda en null y el provider usa ARM_SUBSCRIPTION_ID.
  subscription_id = var.subscription_id

  features {}
}
