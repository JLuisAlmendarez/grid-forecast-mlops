# Cobra por hora (unos 0.26 USD) mientras existe. Todo vive en su propio grupo de recursos: nada
# de aquí debe guardar datos, porque se destruye cada noche.

locals {
  region_short = { westcentralus = "wcus" }[var.location]
  suffix       = "${var.environment}-${local.region_short}"

  tags = {
    project     = "grid-forecast"
    environment = var.environment
    managed_by  = "opentofu"
    owner       = "jose-luis"
    lifetime    = "ephemeral"
  }
}

resource "azurerm_resource_group" "aks" {
  name     = "rg-gridforecast-aks-${local.suffix}"
  location = var.location
  tags     = local.tags
}

resource "azurerm_kubernetes_cluster" "main" {
  name                = "aks-gridforecast-${local.suffix}"
  resource_group_name = azurerm_resource_group.aks.name
  node_resource_group = "rg-gridforecast-aks-nodes-${local.suffix}"
  location            = azurerm_resource_group.aks.location
  dns_prefix          = "gridforecast-${var.environment}"
  sku_tier            = "Free"

  role_based_access_control_enabled = true

  kubernetes_version = "1.36"

  # Para que los pods entren a Azure con su ServiceAccount, sin llaves.
  oidc_issuer_enabled       = true
  workload_identity_enabled = true

  default_node_pool {
    name            = "system"
    node_count      = 2
    vm_size         = "Standard_D2as_v6" # 2 vCPU y 8 GB; hay cuota en West Central US
    os_disk_size_gb = 64

    # Lo mismo que Azure pone por defecto; sin esto, cada plan propone quitarlo.
    upgrade_settings {
      max_surge                     = "10%"
      drain_timeout_in_minutes      = 0
      node_soak_duration_in_minutes = 0
    }
  }

  # Manual: solo los 2 nodos de arriba. En automático, Azure crearía más según la carga.
  node_provisioning_profile {
    mode = "Manual"
  }

  identity {
    type = "SystemAssigned"
  }

  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    network_data_plane  = "cilium"
    network_policy      = "cilium" # para las NetworkPolicy de k8s/apps
    load_balancer_sku   = "standard"
  }

  tags = local.tags
}

# ---------- Workload Identity ----------

data "azurerm_user_assigned_identity" "feature_job" {
  name                = "id-gridforecast-feature-job-${var.environment}"
  resource_group_name = "rg-gridforecast-${local.suffix}"
}

# Solo el ServiceAccount feature-job del namespace apps puede usar esa identidad.
resource "azurerm_federated_identity_credential" "feature_job" {
  name                      = "aks-feature-job"
  user_assigned_identity_id = data.azurerm_user_assigned_identity.feature_job.id
  issuer                    = azurerm_kubernetes_cluster.main.oidc_issuer_url
  audience                  = ["api://AzureADTokenExchange"]
  subject                   = "system:serviceaccount:apps:feature-job"
}
