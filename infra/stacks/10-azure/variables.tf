variable "config_file" {
  description = "Path to the client's config.yaml (the Makefile passes clients/<client>/config.yaml). Every setting lives there."
  type        = string
}

variable "env_file" {
  description = "Optional clients/<client>/env/<env>.yaml overlay (the Makefile passes it with ENV=<env>)."
  type        = string
  default     = ""
}
