targetScope = 'resourceGroup'

@description('Region for the Foundry account. Model router is only available in these five regions.')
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
param accountName string = 'deckcheck${uniqueString(resourceGroup().id)}'

@description('Name of the Foundry project that hosts the Deck Check agents.')
@minLength(2)
@maxLength(64)
param projectName string = 'deck-check'

@description('Object ID of the principal that runs the sample. Leave empty to skip the role assignment. Get it with: az ad signed-in-user show --query id -o tsv')
param developerPrincipalId string = ''

@description('Principal type for the role assignment.')
@allowed([
  'User'
  'Group'
  'ServicePrincipal'
])
param developerPrincipalType string = 'User'

@description('Model router version. 2025-11-18 is the active version and gains new models in place.')
param routerVersion string = '2025-11-18'

@description('Tokens-per-minute capacity, in thousands, for EACH deployment. All three draw on one shared ModelRouter quota pool, so this value times three must fit inside it. A default subscription gets 10. Check with: az cognitiveservices usage list -l <region>')
@minValue(1)
param routerCapacity int = 3

@description('Deployment SKU. Model router supports GlobalStandard and DataZoneStandard.')
@allowed([
  'GlobalStandard'
  'DataZoneStandard'
])
param skuName string = 'GlobalStandard'

param tags tagMap = {
  demo: 'deck-check'
  topic: 'multi-agent-cost-performance-foundry'
}

@description('An underlying model that model router can select. Values must match the model router supported models table.')
type routedModel = {
  @description('Publisher format, for example OpenAI, Meta, xAI or Anthropic.')
  format: string

  @description('Model name, for example gpt-5.4-nano.')
  name: string

  @description('Model version, for example 2026-03-17.')
  version: string
}

@description('Routing profile applied to a model router deployment.')
type routingMode = 'cost' | 'balanced' | 'quality'

@description('A single model deployment on the Foundry account.')
type modelDeployment = {
  @description('Deployment name. The Python sample passes this as the agent model.')
  name: string

  @description('The model to deploy. For a router this is the model-router model itself.')
  model: routedModel

  @description('Routing profile. Omit for a plain, non-router deployment.')
  mode: routingMode?

  @description('Model subset the router may select from. Omit to route across the full set for the mode. Keep at least two models so automatic failover has somewhere to go.')
  subset: routedModel[]?

  @description('Tokens-per-minute capacity in thousands.')
  capacity: int
}

type tagMap = {
  *: string
}

type envSettings = {
  PROJECT_ENDPOINT: string
  ROUTER_EFFICIENT_DEPLOYMENT: string
  ROUTER_BALANCED_DEPLOYMENT: string
  ROUTER_FRONTIER_DEPLOYMENT: string
}

var routerModel routedModel = {
  format: 'OpenAI'
  name: 'model-router'
  version: routerVersion
}

// Nano tier. SpecAgent reads a value straight out of a listing, so a wider quality band is an acceptable trade.
// Every model here is GenerallyAvailable. A Deprecating model is rejected at preflight.
var efficientSubset routedModel[] = [
  {
    format: 'OpenAI'
    name: 'gpt-5.4-nano'
    version: '2026-03-17'
  }
  {
    format: 'OpenAI'
    name: 'gpt-5-nano'
    version: '2025-08-07'
  }
]

// Mid tier. PriceAgent makes a tool call and a judgment, which mid-tier models handle at a fraction of frontier cost.
var balancedSubset routedModel[] = [
  {
    format: 'OpenAI'
    name: 'gpt-5.4-mini'
    version: '2026-03-17'
  }
  {
    format: 'OpenAI'
    name: 'gpt-5-mini'
    version: '2025-08-07'
  }
]

// Frontier tier. ScamAgent decides whether someone loses money, so cost is not a consideration.
var frontierSubset routedModel[] = [
  {
    format: 'OpenAI'
    name: 'gpt-5.5'
    version: '2026-04-24'
  }
  {
    format: 'OpenAI'
    name: 'gpt-5.4'
    version: '2026-03-05'
  }
  {
    format: 'OpenAI'
    name: 'gpt-5'
    version: '2025-08-07'
  }
]

// One router per agent, each with a routing mode and a subset that fits its job.
var deployments modelDeployment[] = [
  {
    name: 'router-efficient'
    model: routerModel
    mode: 'cost'
    subset: efficientSubset
    capacity: routerCapacity
  }
  {
    name: 'router-balanced'
    model: routerModel
    mode: 'balanced'
    subset: balancedSubset
    capacity: routerCapacity
  }
  {
    name: 'router-frontier'
    model: routerModel
    mode: 'quality'
    subset: frontierSubset
    capacity: routerCapacity
  }
]

resource account 'Microsoft.CognitiveServices/accounts@2025-10-01-preview' = {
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
    // The sample authenticates with DefaultAzureCredential, so there is no reason to leave key auth on.
    disableLocalAuth: true
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-10-01-preview' = {
  parent: account
  name: projectName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: 'Deck Check'
    description: 'Buyer-side assistant for a second-hand skateboard gear marketplace.'
  }
}

// demo: deploying model router with a routing mode and model subset
// Cognitive Services rejects concurrent writes to deployments on the same account, so create them one at a time.
// The project is also a write to the account, so it has to finish first or the first deployment hits RequestConflict.
@batchSize(1)
resource modelDeployments 'Microsoft.CognitiveServices/accounts/deployments@2025-10-01-preview' = [
  for deployment in deployments: {
    parent: account
    name: deployment.name
    dependsOn: [
      project
    ]
    sku: {
      name: skuName
      capacity: deployment.capacity
    }
    properties: deployment.?mode == null
      ? {
          model: deployment.model
        }
      : {
          model: deployment.model
          // Omitting routing.models routes across the full supported set for the mode.
          routing: empty(deployment.?subset ?? [])
            ? {
                mode: deployment.mode!
              }
            : {
                mode: deployment.mode!
                models: deployment.subset!
              }
        }
  }
]
// end demo

// Foundry User carries the data plane permissions needed to create agents and call the Responses API.
// The role was renamed from Azure AI User, so assign by ID rather than by name.
var foundryUserRoleDefinitionId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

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

output accountName string = account.name

output projectName string = project.name

@description('Paste these into src/.env.')
output env envSettings = {
  PROJECT_ENDPOINT: 'https://${account.name}.services.ai.azure.com/api/projects/${project.name}'
  ROUTER_EFFICIENT_DEPLOYMENT: deployments[0].name
  ROUTER_BALANCED_DEPLOYMENT: deployments[1].name
  ROUTER_FRONTIER_DEPLOYMENT: deployments[2].name
}
