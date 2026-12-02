<#
  Agenda (ou remove) o backup diário do estado do app no Agendador de Tarefas do Windows.

    .\scripts\agendar_backup.ps1                  # todo dia às 03:00
    .\scripts\agendar_backup.ps1 -Hora 22:30      # outro horário
    .\scripts\agendar_backup.ps1 -Remover         # tira a tarefa
    .\scripts\agendar_backup.ps1 -Agora           # agenda e já roda uma vez para conferir

  Roda como o usuário atual, com o login do Azure (`az login`) dele — o mesmo que o app usa para os vídeos — e sem pedir senha.
  Se o computador estiver desligado na hora, roda assim que ligar. O resultado fica em logs\backup.log; no Agendador, o campo
  "Resultado da última execução" mostra 0 (tudo certo), 2 (backup local feito, mas a nuvem falhou: provavelmente `az login` venceu) ou 1 (falhou).
#>
param(
  [string]$Hora = '03:00',
  [switch]$Remover,
  [switch]$Agora
)

$nome = 'Fabrica de Videos - backup do estado'

if ($Remover) {
  Unregister-ScheduledTask -TaskName $nome -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "Tarefa '$nome' removida (se existia)."
  return
}

$fabrica = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $fabrica '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Não achei $python. Crie o ambiente da fábrica antes (veja o README)." }
New-Item -ItemType Directory -Force -Path (Join-Path $fabrica 'logs') | Out-Null

$comando = "cd /d `"$fabrica`" && `"$python`" -m kids_story_factory backup-state >> logs\backup.log 2>&1"
$acao = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c $comando"
$gatilho = New-ScheduledTaskTrigger -Daily -At $Hora
$ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Register-ScheduledTask -TaskName $nome -Action $acao -Trigger $gatilho -Settings $ajustes -Force `
  -Description 'Copia o banco, a fila e o controle da nuvem da fábrica de vídeos para data\backups\auto e para o Azure (conferido por hash).' | Out-Null
Write-Host "Tarefa '$nome' agendada para todo dia às $Hora. Log: $fabrica\logs\backup.log"

if ($Agora) {
  Start-ScheduledTask -TaskName $nome
  Write-Host 'Rodando uma vez agora; veja logs\backup.log em alguns segundos.'
}
