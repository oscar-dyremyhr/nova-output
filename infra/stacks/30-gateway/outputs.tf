output "gateway_url" {
  description = "Base URL. MCP endpoint is <url>/mcp (oauth) or <url>/public/mcp (public)."
  value       = module.gateway.url
}

output "acr_login_server" {
  description = "Push the gateway image here: az acr login -n <name>; docker push <server>/nova-gateway:<tag>"
  value       = module.gateway.acr_login_server
}
