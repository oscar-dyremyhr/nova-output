# Nova gateway (Path B MCP server) on Azure Container Apps.
# Until the gateway image exists, a public placeholder image runs so the URL,
# identity and wiring can be tested end to end.
#
# The gateway's user-assigned managed identity is created in stack 10-azure and
# registered as a Databricks service principal in stack 20-databricks, so it reads
# metric views without any stored Databricks secret.

resource "azurerm_container_registry" "this" {
  name                = var.names.container_registry
  resource_group_name = var.resource_group_name
  location            = var.location
  sku                 = var.gateway.registry_sku
  admin_enabled       = false
  tags                = var.tags
}

resource "azurerm_role_assignment" "gateway_acr_pull" {
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPull"
  principal_id         = var.identity_principal_id
}

resource "azurerm_container_app_environment" "this" {
  name                       = var.names.container_app_environment
  resource_group_name        = var.resource_group_name
  location                   = var.location
  log_analytics_workspace_id = var.log_analytics_workspace_id
  tags                       = var.tags
}

resource "azurerm_container_app" "gateway" {
  name                         = var.names.gateway_app
  container_app_environment_id = azurerm_container_app_environment.this.id
  resource_group_name          = var.resource_group_name
  revision_mode                = var.gateway.revision_mode
  tags                         = var.tags

  identity {
    type         = "UserAssigned"
    identity_ids = [var.identity_id]
  }

  registry {
    server   = azurerm_container_registry.this.login_server
    identity = var.identity_id
  }

  secret {
    name  = "appinsights-connection-string"
    value = var.application_insights_connection_string
  }

  ingress {
    external_enabled = var.gateway.external_ingress
    target_port      = var.gateway.port
    transport        = var.gateway.transport

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = var.gateway.min_replicas
    max_replicas = var.gateway.max_replicas

    container {
      name   = "gateway"
      image  = var.gateway.image
      cpu    = var.gateway.cpu
      memory = var.gateway.memory

      env {
        name        = "APPLICATIONINSIGHTS_CONNECTION_STRING"
        secret_name = "appinsights-connection-string"
      }

      env {
        name  = "AZURE_CLIENT_ID" # tells DefaultAzureCredential which identity to use
        value = var.identity_client_id
      }

      dynamic "env" {
        for_each = var.environment
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }

  depends_on = [azurerm_role_assignment.gateway_acr_pull]
}
