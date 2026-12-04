variable "config_file" {
  description = "Path to clients/<client>/config.yaml."
  type        = string
}

variable "env_file" {
  description = "Optional per-environment overlay, clients/<client>/env/<env>.yaml (make ... ENV=<env>). Empty = config_file alone."
  type        = string
  default     = ""
}
