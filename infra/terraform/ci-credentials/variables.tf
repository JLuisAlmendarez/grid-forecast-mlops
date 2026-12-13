variable "location" {
  type        = string
  description = "Region de azure donde se crean los recursos"
  default     = "eastus2"
}

variable "subscription_id" {
  type        = string
  description = "Suscripción de Azure donde se crean los recursos."
  default     = null
}
