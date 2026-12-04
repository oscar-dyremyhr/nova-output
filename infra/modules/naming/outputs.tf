output "names" {
  description = "Resource key => final name. Validated against each resource type's rules."
  value       = local.names

  precondition {
    condition     = length(local.invalid) == 0
    error_message = "These names break Azure/Databricks naming rules. Shorten the abbreviation/word, change the pattern, or set naming.overrides:\n${join("\n", local.invalid)}"
  }
}

output "group_prefix" {
  description = "Prefix for Entra/Databricks group names, e.g. acme-prd, or sales-acme-prd with a product."
  value       = local.group_prefix
}

output "group_name_for_role" {
  description = "Role key => localised group name for the fixed roles (admins, users)."
  value       = { for k, w in local.roles : k => join(local.sep, compact([local.group_prefix, w])) }
}

output "product" {
  description = "naming.product, \"\" when not set. Used for the product tag (no tag when empty)."
  value       = local.product
}

output "tags" {
  description = "Tags every resource gets from naming: { product = <product> }, or {} when product is empty."
  value       = local.product == "" ? {} : { product = local.product }
}

output "separator" {
  value = local.sep
}

output "action_group_short_name" {
  value = local.action_group_short
}
