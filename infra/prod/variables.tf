variable "region" {
  type    = string
  default = "us-east-1"
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.region))
    error_message = "Choose a standard commercial region."
  }
}
variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "Enter your 12-digit AWS account ID."
  }
}
variable "client_cidr" {
  type        = string
  description = "Approved source IPv4 CIDR for the dashboard."
  validation {
    condition     = can(cidrnetmask(var.client_cidr)) && try(tonumber(split("/", var.client_cidr)[1]) >= 8, false)
    error_message = "Use a restricted IPv4 range, preferably your public address with /32."
  }
}
variable "alert_email" {
  type = string
  validation {
    condition     = can(regex("^[^ @]+@[^ @]+[.][^ @]+$", var.alert_email))
    error_message = "Provide an email address for alerts."
  }
}
variable "monthly_budget" {
  type        = number
  default     = 250
  description = "Monthly threshold in USD for the entire AWS account."
  validation {
    condition     = var.monthly_budget > 0
    error_message = "Set a positive budget."
  }
}
variable "min_instances" {
  type    = number
  default = 2
  validation {
    condition     = contains([2, 3, 4, 5], var.min_instances)
    error_message = "Keep at least one scale-out slot and respect the environment minimum."
  }
}
variable "ami_id" {
  type        = string
  default     = null
  description = "Optional tested AL2023 x86_64 AMI. Defaults to the public SSM parameter."
  validation {
    condition     = var.ami_id == null || can(regex("^ami-[a-f0-9]{17}$", var.ami_id))
    error_message = "Use a full AMI ID."
  }
}
variable "certificate_arn" {
  type     = string
  nullable = false
  validation {
    condition     = var.certificate_arn == null || can(regex("^arn:aws:acm:${var.region}:${var.account_id}:certificate/[a-f0-9-]{36}$", var.certificate_arn))
    error_message = "The ACM certificate must be in this region and account."
  }
}
variable "domain" {
  type     = string
  nullable = false
  validation {
    condition     = (var.domain == null && var.certificate_arn == null) || (var.certificate_arn != null && can(regex("^[a-z0-9.-]+[.][a-z]+$", var.domain)))
    error_message = "Set a certificate ARN and matching lowercase domain together."
  }
}
variable "zone_id" {
  type        = string
  default     = null
  description = "Existing public Route 53 zone. When omitted, configure DNS outside Terraform."
  validation {
    condition     = var.zone_id == null || (var.domain != null && can(regex("^Z[A-Z0-9]+$", var.zone_id)))
    error_message = "Provide a valid hosted zone ID and domain."
  }
}
variable "allow_teardown" {
  type        = bool
  default     = false
  description = "Disable ALB and RDS deletion protection for a reviewed teardown."
}
