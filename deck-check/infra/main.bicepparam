using 'main.bicep'

// Model router runs in australiaeast, eastus2, southindia, swedencentral and westus3.
// Availability is not the same as quota: check that ModelRouter has a non-zero limit
// in the region you pick, because a fresh subscription often has zero.
//   az cognitiveservices usage list -l <region> --query "[?contains(name.value,'ModelRouter')]" -o table
param location = 'eastus2'

// az ad signed-in-user show --query id -o tsv
param developerPrincipalId = ''

param developerPrincipalType = 'User'

// Three router deployments share one ModelRouter quota pool, so 3 x routerCapacity
// must fit inside its limit. A default subscription gets 10.
param routerCapacity = 3
