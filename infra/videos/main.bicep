// Acervo de vídeos (opcional): grupo de recursos + conta de armazenamento.
// O app da fábrica guarda aqui uma cópia de todo vídeo pronto (histórias, documentários, avulsos, aulas e clipes).
// Troque os nomes de exemplo pelos SEUS (a conta de armazenamento precisa ser única no Azure inteiro).
//
// Conferir antes de aplicar:
//   az deployment sub what-if -l brazilsouth -n acervo-videos -f infra/videos/main.bicep //     -p resourceGroupName=rg-seus-videos storageAccountName=stseusvideos operatorObjectId=<id>
// Aplicar: o mesmo comando trocando "what-if" por "create".
// <id> = az ad signed-in-user show --query id -o tsv
// Depois: em fabrica/config/settings.yaml, cloud.provider: azure e cloud.account_url: https://<conta>.blob.core.windows.net
targetScope = 'subscription'

@description('Região dos recursos: escolha a mais próxima de você (ex.: brazilsouth).')
param location string = 'brazilsouth'

@description('Nome do grupo de recursos (ex.: rg-seus-videos).')
param resourceGroupName string

@description('Nome da conta de armazenamento (ex.: stseusvideos; único no Azure, 3 a 24 letras minúsculas e números).')
@minLength(3)
@maxLength(24)
param storageAccountName string

@description('Object ID (Entra ID) de quem usa o app: recebe permissão de ler e gravar os vídeos.')
param operatorObjectId string

var tags = {
  project: 'fabrica-de-videos-ia'
  environment: 'production'
  managed_by: 'bicep'
  purpose: 'Acervo dos videos prontos da fabrica de videos'
}

resource rg 'Microsoft.Resources/resourceGroups@2024-11-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module storage 'storage.bicep' = {
  name: 'acervo-videos-storage'
  scope: rg
  params: {
    location: location
    storageAccountName: storageAccountName
    operatorObjectId: operatorObjectId
    tags: tags
  }
}

output resourceGroup string = rg.name
output storageAccount string = storage.outputs.accountName
output blobEndpoint string = storage.outputs.blobEndpoint
output container string = storage.outputs.containerName
