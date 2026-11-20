output "config" {
  description = "The client's resolved configuration (defaults + naming template + client file)."
  value       = local.config

  precondition {
    condition     = length(local.errors) == 0
    error_message = "Invalid settings in ${var.config_file}:\n- ${join("\n- ", local.errors)}"
  }
}
