variable "client_code" {
  type = string
}

variable "environment" {
  description = "Environment key (sbx, dev, prd). Shown in names as naming.environment_names[environment]."
  type        = string
}

variable "location" {
  type = string
}

variable "naming" {
  description = "Per-client naming convention. See naming-templates/ and docs/NAMING.md."
  type = object({
    # Order of the parts in every name. Allowed parts: type, product, client, env, region, purpose.
    # "purpose" is a qualifier like "gateway" or "managed" for resources that need one.
    # Default follows Microsoft CAF: <type>-<workload>-<env>, workload = [product] client purpose.
    pattern = optional(list(string), ["type", "product", "client", "purpose", "env"])

    # Per-resource-type pattern, for types with tight length limits, e.g. { key_vault = ["type", "client", "env"] }.
    type_patterns = optional(map(list(string)), {})
    separator     = optional(string, "-")
    product       = optional(string, "") # empty or null = left out of every name

    # Words for the environment keys, e.g. { sbx = "sandkasse", prd = "prod" }.
    environment_names = optional(map(string), {})

    # Short region codes used when "region" is in the pattern.
    region_codes = optional(map(string), {
      swedencentral = "sec"
      norwayeast    = "noe"
      norwaywest    = "now"
      westeurope    = "weu"
      northeurope   = "neu"
    })

    # Resource-type abbreviations (the "type" part). Missing keys fall back to the
    # English CAF defaults in main.tf.
    abbreviations = optional(map(string), {})

    # Qualifier words (the "purpose" part), e.g. { gateway = "gateway", managed = "managed" }.
    purposes = optional(map(string), {})

    # Group role words, e.g. { admins = "administratorer", users = "brukere" }.
    roles = optional(map(string), {})

    # Exact names for specific resources, bypassing the pattern. Keys as in outputs.names.
    overrides = optional(map(string), {})

    # Append a short random suffix to globally unique names (storage, key vault, registry).
    unique_suffix = optional(bool, true)
  })
  default = {}

  validation {
    condition     = alltrue([for p in flatten([var.naming.pattern, values(var.naming.type_patterns)]) : contains(["type", "product", "client", "env", "region", "purpose"], p)])
    error_message = "naming.pattern and naming.type_patterns may only contain: type, product, client, env, region, purpose."
  }

  validation {
    condition     = contains(var.naming.pattern, "client") && contains(var.naming.pattern, "env")
    error_message = "naming.pattern must include client and env, or names collide between clients/environments."
  }
}

variable "suffix_override" {
  description = "Fixed suffix instead of a random one. Used by the 00-preview stack to show names without creating anything."
  type        = string
  default     = null
}
