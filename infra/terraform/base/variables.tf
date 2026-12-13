variable "location" {
  type        = string
  description = "Región de Azure donde se crean los recursos."
  default     = "westcentralus"

  validation {
    condition     = contains(["westcentralus"], var.location)
    error_message = "Para usar otra región hay que agregar su abreviatura en main.tf."
  }
}

variable "environment" {
  type        = string
  description = "Entorno; forma parte del nombre de los recursos."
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

variable "monthly_budget" {
  type        = number
  description = "Presupuesto mensual en USD, la moneda de facturación de la cuenta."
  default     = 10
}
