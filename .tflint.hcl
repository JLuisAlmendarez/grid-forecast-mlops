plugin "terraform" {
  enabled = true
  preset  = "recommended"
}

# Conoce los valores válidos de Azure, como los tamaños de máquina.
plugin "azurerm" {
  enabled = true
  version = "0.33.0"
  source  = "github.com/terraform-linters/tflint-ruleset-azurerm"
}
