// Cofre de chaves da fábrica (Azure Key Vault): OpenAI, ElevenLabs e a conexão de hospedagem do Instagram.
// O app só lê o cofre quando a variável KSF_KEYVAULT_NAME está definida (ver fabrica/src/kids_story_factory/cofre.py);
// sem ela, tudo continua vindo do .env como hoje.
//
// Pode ficar no mesmo grupo dos vídeos (troque rg-seus-videos e kv-seu-cofre pelos seus nomes). Conferir antes de aplicar:
//   az deployment group what-if -g rg-seus-videos -n cofre -f infra/keyvault/main.bicep -p vaultName=kv-seu-cofre operatorObjectId=<id>
// Aplicar: o mesmo comando trocando "what-if" por "create".
// <id> = az ad signed-in-user show --query id -o tsv
targetScope = 'resourceGroup'

@description('Região do cofre (a mesma dos outros recursos da fábrica).')
param location string = 'brazilsouth'

@description('Nome do cofre (ex.: kv-seu-cofre; único no Azure, 3 a 24 caracteres: letras, números e hífen).')
@minLength(3)
@maxLength(24)
param vaultName string

@description('Object ID (Entra ID) de quem usa o app: pode ler e cadastrar segredos.')
param operatorObjectId string

@description('Proteção contra apagar de vez: depois de ligada, NÃO dá para desligar, e o nome do cofre fica preso pelos dias de retenção se ele for excluído.')
param purgeProtection bool = true

var tags = {
  project: 'fabrica-de-videos-ia'
  environment: 'production'
  managed_by: 'bicep'
  purpose: 'Chaves de API da fabrica de videos'
}

// Key Vault Secrets Officer: ler, criar e atualizar segredos (não gerencia o cofre em si).
var secretsOfficerRoleId = 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'

resource vault 'Microsoft.KeyVault/vaults@2024-11-01' = {
  name: vaultName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 30
    enablePurgeProtection: purgeProtection ? true : null
    publicNetworkAccess: 'Enabled'
  }
}

resource operatorRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: vault
  name: guid(vault.id, operatorObjectId, secretsOfficerRoleId)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', secretsOfficerRoleId)
    principalId: operatorObjectId
    principalType: 'User'
  }
}

output vaultName string = vault.name
output vaultUri string = vault.properties.vaultUri
