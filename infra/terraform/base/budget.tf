data "azurerm_subscription" "current" {}

# Solo avisa: no apaga nada. Cubre toda la suscripción, porque AKS crea sus nodos en otro grupo.
resource "azurerm_consumption_budget_subscription" "monthly" {
  name            = "budget-gridforecast-${var.environment}"
  subscription_id = data.azurerm_subscription.current.id

  amount     = var.monthly_budget
  time_grain = "Monthly"

  time_period {
    start_date = "2026-12-01T00:00:00Z"
  }

  dynamic "notification" {
    for_each = toset([50, 80])

    content {
      operator       = "GreaterThanOrEqualTo"
      threshold      = notification.value
      threshold_type = "Actual"
      contact_roles  = ["Owner"] # así el correo no queda en un repo público
    }
  }
}
