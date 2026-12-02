<#
  Envia para o Key Vault as chaves que estão no .env da fábrica (uma vez, depois que o cofre existir).
  Não imprime nenhum valor. Cada chave vai por um arquivo temporário que é apagado em seguida.

  Uso (PowerShell, com `az login` feito):
    .\infra\keyvault\enviar-chaves.ps1 -Cofre kv-seu-cofre
    .\infra\keyvault\enviar-chaves.ps1 -Cofre kv-seu-cofre -SoMostrar   # só lista o que enviaria

  Quais chaves: as mesmas de CHAVES_NO_COFRE em fabrica/src/kids_story_factory/cofre.py.
#>
param(
  [Parameter(Mandatory = $true)][string]$Cofre,
  [string]$Env = (Join-Path $PSScriptRoot '..\..\fabrica\.env'),
  [switch]$SoMostrar
)

$chaves = 'OPENAI_API_KEY', 'OPENAI_ADMIN_KEY', 'ELEVENLABS_API_KEY', 'AZURE_STAGING_CONNECTION_STRING'

$valores = @{}
foreach ($linha in Get-Content -LiteralPath $Env -Encoding UTF8) {
  if ($linha -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)$') { $valores[$Matches[1]] = $Matches[2].Trim().Trim('"').Trim("'") }
}

foreach ($chave in $chaves) {
  $nome = $chave.Replace('_', '-')
  if (-not $valores[$chave]) { Write-Host "pulando $chave (não está no .env)"; continue }
  if ($SoMostrar) { Write-Host "enviaria $chave -> segredo '$nome'"; continue }
  $tmp = [IO.Path]::GetTempFileName()
  try {
    [IO.File]::WriteAllText($tmp, $valores[$chave], [Text.UTF8Encoding]::new($false))
    az keyvault secret set --vault-name $Cofre --name $nome --file $tmp --encoding utf-8 --only-show-errors -o none
    if ($LASTEXITCODE -ne 0) { throw "falhou ao enviar $chave" }
    Write-Host "ok $chave -> '$nome'"
  } finally {
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
  }
}
