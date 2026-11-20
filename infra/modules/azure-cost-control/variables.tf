variable "names" {
  type = map(string)
}

variable "action_group_short_name" {
  description = "Max 12 characters."
  type        = string
}

variable "resource_group_name" {
  type = string
}

variable "resource_group_id" {
  type = string
}

variable "subscription_id" {
  type = string
}

variable "tags" {
  type = map(string)
}

variable "alert_emails" {
  type = list(string)
}

variable "cost" {
  description = "config.yaml: cost"
  type = object({
    time_grain          = string
    budget_amount       = number
    subscription_budget = number
    actual_thresholds   = list(number)
    forecast_threshold  = number
    anomaly_alert       = bool
  })
}
