variable "location" {
  type        = string
  description = "Region de azure donde se crean los recursos"
  default     = "westcentralus"

  validation {
    condition     = contains(["eastus2", "westus3", "westcentralus"], var.location)
    error_message = "location debe ser \"eastus2\", \"westus3\" o \"westcentralus\" (ver ADR-003)."
  }
}

variable "environment" {
  type        = string
  description = "entorno donde corre la infrestructura"
  default     = "dev"

  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment debe ser \"dev\" o \"prod\"."
  }
}

variable "data_admin_object_id" {
  type        = string
  description = "Object ID en Entra ID de la persona que administra los datos (acceso de DVC)."
}

variable "subscription_id" {
  type        = string
  description = "Suscripción de Azure donde se crean los recursos."
  default     = null
}
