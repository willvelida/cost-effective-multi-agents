using 'main.bicep'

// australiaeast and eastus2 both carry gpt-5-mini and model-router. Availability is not
// the same as quota: check both before you deploy, because a Free Tier subscription has
// a non-zero limit for only a handful of models.
//   az cognitiveservices usage list -l <region> -o table
param location = 'australiaeast'

// az ad signed-in-user show --query id -o tsv
// Leave empty to skip the Foundry User and Log Analytics Reader assignments.
param developerPrincipalId = ''

param developerPrincipalType = 'User'

// Free Tier gives gpt-5-mini a limit of 500, so 100 leaves room for batches of drills.
param chatCapacity = 100

// ModelRouter quota is 30 on Free Tier, and a soft-deleted Foundry account keeps holding
// whatever it was using until you purge it. 10 fits either way.
//   az cognitiveservices account list-deleted -o table
param routerCapacity = 10

// A drill batch produces a lot of spans. Raise this if the cap starts dropping data.
param dailyQuotaGb = 1
