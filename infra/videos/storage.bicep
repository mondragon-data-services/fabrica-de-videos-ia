// Conta de armazenamento do acervo de vídeos. Escolhas:
// - Sem chave de acesso e sem acesso público: só entra quem tem permissão no Entra ID (login do Azure).
// - LRS: uma cópia a mais além da que fica no computador e da que está no YouTube; redundância geográfica não compensa.
// - Vídeo pronto quase nunca é lido de novo: depois de 30 dias vai sozinho para a camada "cool" (mais barata).
// - Exclusão reversível por 14 dias e versões guardadas por 30: apagar ou sobrescrever por engano tem volta.
param location string
param storageAccountName string
param operatorObjectId string
param tags object

@description('Contêiner único; as pastas dentro dele separam o tipo de vídeo (historias/, documentarios/, avulsos/, aulas/, clipes/).')
param containerName string = 'videos'

// Storage Blob Data Contributor: ler, gravar e apagar blobs — nada de gerenciar a conta.
var blobDataContributor = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'ba92f5b4-2d11-453d-a403-e96b0029c9fe')

resource account 'Microsoft.Storage/storageAccounts@2025-01-01' = {
  name: storageAccountName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    accessTier: 'Hot'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    allowCrossTenantReplication: false
    defaultToOAuthAuthentication: true
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: 'Enabled' // o app roda num computador comum, sem rede privada; a trava é o login
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2025-01-01' = {
  parent: account
  name: 'default'
  properties: {
    isVersioningEnabled: true
    deleteRetentionPolicy: {
      enabled: true
      days: 14
    }
    containerDeleteRetentionPolicy: {
      enabled: true
      days: 14
    }
  }
}

resource container 'Microsoft.Storage/storageAccounts/blobServices/containers@2025-01-01' = {
  parent: blobService
  name: containerName
  properties: {
    publicAccess: 'None'
  }
}

resource lifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2025-01-01' = {
  parent: account
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'videos-para-cool-depois-de-30-dias'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: {
              blobTypes: [
                'blockBlob'
              ]
              prefixMatch: [
                '${containerName}/'
              ]
            }
            actions: {
              baseBlob: {
                tierToCool: {
                  daysAfterModificationGreaterThan: 30
                }
              }
              version: {
                delete: {
                  daysAfterCreationGreaterThan: 30
                }
              }
            }
          }
        }
      ]
    }
  }
  dependsOn: [
    blobService
  ]
}

resource operatorAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, operatorObjectId, blobDataContributor)
  scope: account
  properties: {
    principalId: operatorObjectId
    principalType: 'User'
    roleDefinitionId: blobDataContributor
  }
}

output accountName string = account.name
output blobEndpoint string = account.properties.primaryEndpoints.blob
output containerName string = container.name
