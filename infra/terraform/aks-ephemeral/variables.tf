variable "environment" {
  type        = string
  description = "Entorno; forma parte del nombre de los recursos."
  default     = "dev"

  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment debe ser \"dev\" o \"prod\"."
  }
}

variable "location" {
  type        = string
  description = "Región de Azure; la misma del módulo base."
  default     = "westcentralus"

  validation {
    condition     = contains(["westcentralus"], var.location)
    error_message = "Para usar otra región hay que agregar su abreviatura en main.tf."
  }
}

variable "subscription_id" {
  type        = string
  description = "Suscripción de Azure donde se crean los recursos."
  default     = null
}
