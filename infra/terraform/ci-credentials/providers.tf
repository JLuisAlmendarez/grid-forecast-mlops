provider "azurerm" {
  # Se aplica a mano: el valor sale de terraform.tfvars.
  subscription_id = var.subscription_id

  features {}
}
