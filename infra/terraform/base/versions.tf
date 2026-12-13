terraform {
  required_version = "~> 1.13"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 5.0"
    }
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.0"
    }
  }

  # Lo crea infra/bootstrap-state.sh. Se entra con Entra ID (az login u OIDC), nunca con llaves.
  backend "azurerm" {
    storage_account_name = "stgridforecasttfstate"
    container_name       = "base"
    key                  = "terraform.tfstate"
    use_azuread_auth     = true
  }
}
