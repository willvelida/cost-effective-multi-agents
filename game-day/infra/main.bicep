targetScope = 'resourceGroup'

@description('Region for every resource. Must carry gpt-5-mini and model-router. australiaeast and eastus2 both do.')
@allowed([
  'australiaeast'
  'eastus2'
  'southindia'
  'swedencentral'
  'westus3'
])
param location string = 'australiaeast'

@description('Name of the Foundry account. Becomes the custom subdomain, so it must be globally unique.')
@minLength(3)
@maxLength(24)
param accountName string = 'gameday${uniqueString(resourceGroup().id)}'

@description('Name of the Foundry project that hosts the game-day crew.')
@minLength(2)
@maxLength(64)
param projectName string = 'game-day-crew'

@description('Name of the Log Analytics workspace the anomaly queries run against.')
param workspaceName string = 'log-game-day-crew'

@description('Name of the workspace-based Application Insights resource the crew exports to.')
param appInsightsName string = 'appi-game-day-crew'

@description('Object ID of the principal that runs the sample. Leave empty to skip both role assignments. Get it with: az ad signed-in-user show --query id -o tsv')
param developerPrincipalId string = ''

@description('Principal type for the role assignments.')
@allowed([
  'User'
  'Group'
  'ServicePrincipal'
])
param developerPrincipalType string = 'User'

@description('Workhorse chat model the three specialist agents run on.')
param chatModel routedModel = {
  format: 'OpenAI'
  name: 'gpt-5-mini'
  version: '2025-08-07'
}

@description('Tokens-per-minute capacity, in thousands, for the chat deployment. Four agents running batches of drills need headroom, or real 429s muddy the deliberate rogue path.')
@minValue(1)
param chatCapacity int = 100

@description('Model router version. 2025-11-18 is the active version and gains new models in place.')
param routerVersion string = '2025-11-18'

@description('Tokens-per-minute capacity, in thousands, for the router deployment. A Free Tier subscription gets 30, and a soft-deleted account can still be holding some of it.')
@minValue(1)
param routerCapacity int = 10

@description('Routing profile for the router deployment. Omitting the model subset routes across the full supported set for the mode, which is what makes gen_ai.response.model vary call to call.')
@allowed([
  'cost'
  'balanced'
  'quality'
])
param routerMode string = 'balanced'

@description('Deployment SKU. Both deployments use the same one.')
@allowed([
  'GlobalStandard'
  'DataZoneStandard'
])
param skuName string = 'GlobalStandard'

@description('Daily ingestion cap for the Log Analytics workspace, in GB. Batches of drills can produce a lot of spans. Set to -1 to remove the cap.')
param dailyQuotaGb int = 1

param tags tagMap = {
  demo: 'game-day-crew'
  topic: 'multi-agent-observability-opentelemetry'
}

@description('A model that can be deployed or selected by the router.')
type routedModel = {
  @description('Publisher format, for example OpenAI.')
  format: string

  @description('Model name, for example gpt-5-mini.')
  name: string

  @description('Model version, for example 2025-08-07.')
  version: string
}

type tagMap = {
  *: string
}

type envSettings = {
  FOUNDRY_PROJECT_ENDPOINT: string
  FOUNDRY_MODEL: string
  ROUTER_DEPLOYMENT_NAME: string
  LOG_ANALYTICS_WORKSPACE_ID: string
}

var routerDeploymentName = 'model-router'

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-07-01' = {
  name: workspaceName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
    workspaceCapping: {
      dailyQuotaGb: dailyQuotaGb
    }
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

// Workspace-based, so spans land in AppDependencies and metrics in AppMetrics where the KQL can reach them.
resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    IngestionMode: 'LogAnalytics'
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource account 'Microsoft.CognitiveServices/accounts@2026-05-01' = {
  name: accountName
  location: location
  tags: tags
  kind: 'AIServices'
  sku: {
    name: 'S0'
  }
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    allowProjectManagement: true
    customSubDomainName: accountName
    publicNetworkAccess: 'Enabled'
    // The crew authenticates with AzureCliCredential, so there is no reason to leave key auth on.
    disableLocalAuth: true
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2026-05-01' = {
  parent: account
  name: projectName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: 'Game Day Crew'
    description: 'Incident drill crew: a commander delegating to logs, metrics and runbook specialists.'
  }
}

// Cognitive Services rejects concurrent writes to deployments on the same account, so create them one at a time.
// The project is also a write to the account, so it has to finish first or the first deployment hits RequestConflict.
@batchSize(1)
resource modelDeployments 'Microsoft.CognitiveServices/accounts/deployments@2026-05-01' = [
  for deployment in [
    {
      name: chatModel.name
      sku: {
        name: skuName
        capacity: chatCapacity
      }
      properties: {
        model: chatModel
      }
    }
    {
      name: routerDeploymentName
      sku: {
        name: skuName
        capacity: routerCapacity
      }
      properties: {
        model: {
          format: 'OpenAI'
          name: routerDeploymentName
          version: routerVersion
        }
        routing: {
          mode: routerMode
        }
      }
    }
  ]: {
    parent: account
    name: deployment.name
    dependsOn: [
      project
    ]
    sku: deployment.sku
    properties: deployment.properties
  }
]

// demo: connecting Application Insights to the Foundry project
// With this connection in place, FoundryChatClient.configure_azure_monitor() reads the connection
// string off the project, so the app never needs APPLICATIONINSIGHTS_CONNECTION_STRING.
// Only one AppInsights connection is allowed per project.
resource appInsightsConnection 'Microsoft.CognitiveServices/accounts/projects/connections@2026-05-01' = {
  parent: project
  name: 'appinsights'
  properties: {
    category: 'AppInsights'
    target: appInsights.id
    authType: 'ApiKey'
    isSharedToAll: true
    credentials: {
      key: appInsights.properties.ConnectionString
    }
    metadata: {
      ApiType: 'Azure'
      ResourceId: appInsights.id
    }
  }
}
// end demo

// Foundry User carries the data plane permissions needed to run agents against the project.
// The role was renamed from Azure AI User, so assign by ID rather than by name.
var foundryUserRoleDefinitionId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

// Log Analytics Reader is what lets the same principal run queries/anomaly.kql against the workspace.
var logAnalyticsReaderRoleDefinitionId = '73c42c96-874c-492b-b04d-ab87d138a893'

resource foundryUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(developerPrincipalId)) {
  scope: account
  name: guid(account.id, developerPrincipalId, foundryUserRoleDefinitionId)
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      foundryUserRoleDefinitionId
    )
    principalId: developerPrincipalId
    principalType: developerPrincipalType
  }
}

resource logAnalyticsReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(developerPrincipalId)) {
  scope: workspace
  name: guid(workspace.id, developerPrincipalId, logAnalyticsReaderRoleDefinitionId)
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      logAnalyticsReaderRoleDefinitionId
    )
    principalId: developerPrincipalId
    principalType: developerPrincipalType
  }
}

output accountName string = account.name

output projectName string = project.name

@description('Paste these into src/.env.')
output env envSettings = {
  FOUNDRY_PROJECT_ENDPOINT: 'https://${account.name}.services.ai.azure.com/api/projects/${project.name}'
  FOUNDRY_MODEL: chatModel.name
  ROUTER_DEPLOYMENT_NAME: routerDeploymentName
  LOG_ANALYTICS_WORKSPACE_ID: workspace.properties.customerId
}
