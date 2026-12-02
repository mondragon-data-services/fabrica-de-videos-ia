# Fábrica de Vídeos com IA: instalador para Windows 10/11
# Como rodar: clique com o botão direito neste arquivo > "Executar com o PowerShell"
# (ou, no PowerShell:  powershell -ExecutionPolicy Bypass -File .\instalar.ps1)
#
# O que ele faz (pergunta antes de instalar qualquer programa):
#   1. Python 3.14, FFmpeg, Node.js e Git (pelo winget)
#   2. Ambiente Python da fábrica (fabrica\.venv) com as versões testadas
#   3. Arquivo de chaves fabrica\.env (abre no Bloco de Notas; o conteúdo nunca é mostrado)
#   4. Skills de terceiros para o Claude Code (HyperFrames, ElevenLabs, video-use) e o Claude Code
#   5. Pastas, planilha modelo e trilhas próprias da fábrica; conferência das chaves

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$Raiz = $PSScriptRoot
$HyperFrames = "hyperframes@0.8.94"   # a versão testada; atualize só depois de rodar os testes

Write-Host ""
Write-Host "=== Fábrica de Vídeos com IA: instalação ===" -ForegroundColor Yellow
Write-Host ""

function Tem($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

function Pergunta($texto) {
    $r = Read-Host "$texto (S/N)"
    return ($r -match '^[sSyY]')
}

function Atualiza-Path {
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
}

function Instala($nome, $cmd, $id) {
    if (Tem $cmd) { Write-Host "  [ok] $nome já instalado" -ForegroundColor Green; return }
    if (-not (Tem "winget")) {
        Write-Host "  [!] $nome não encontrado e o winget não está disponível. Instale à mão (veja docs\primeiros-passos.md)." -ForegroundColor Red
        return
    }
    if (Pergunta "  $nome não encontrado. Instalar agora com o winget?") {
        winget install --id $id -e --accept-source-agreements --accept-package-agreements
        Atualiza-Path
    }
}

function Python314 {
    if (Tem "py") {
        try { & py -3.14 --version *> $null; if ($LASTEXITCODE -eq 0) { return @("py", "-3.14") } } catch {}
    }
    if (Tem "python") {
        $v = & python -c "import sys; print('%d.%d' % sys.version_info[:2])"
        if ($v -eq "3.14") { return @("python") }
    }
    return $null
}

# ---------------------------------------------------------------------------
Write-Host "1) Programas" -ForegroundColor Cyan
if (-not (Python314)) { Instala "Python 3.14" "__python314__" "Python.Python.3.14" }
else { Write-Host "  [ok] Python 3.14 já instalado" -ForegroundColor Green }
Instala "FFmpeg (build completo)" "ffmpeg" "Gyan.FFmpeg"
Instala "Node.js LTS" "node" "OpenJS.NodeJS.LTS"
Instala "Git" "git" "Git.Git"

# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "2) Ambiente Python da fábrica (fabrica\.venv)" -ForegroundColor Cyan
$venvPy = Join-Path $Raiz "fabrica\.venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    $py = Python314
    if (-not $py) { throw "Python 3.14 não encontrado. Instale-o e rode este instalador de novo." }
    $exe = $py[0]; $args314 = @($py | Select-Object -Skip 1)
    & $exe @args314 -m venv (Join-Path $Raiz "fabrica\.venv")
}
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $Raiz "fabrica\requirements.lock") --quiet
& $venvPy -m pip install -e (Join-Path $Raiz "fabrica") --no-deps --quiet
Write-Host "  [ok] bibliotecas instaladas (versões travadas em fabrica\requirements.lock)" -ForegroundColor Green
if (Pergunta "  Instalar também as ferramentas de desenvolvimento (testes, lint, pre-commit)?") {
    & $venvPy -m pip install -r (Join-Path $Raiz "fabrica\requirements-dev.txt") pre-commit --quiet
    if (Tem "git") { & $venvPy -m pre_commit install }
    Write-Host "  [ok] ferramentas de desenvolvimento instaladas" -ForegroundColor Green
}

# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "3) Suas chaves (fabrica\.env)" -ForegroundColor Cyan
$envFile = Join-Path $Raiz "fabrica\.env"
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $Raiz "fabrica\.env.example") $envFile
    Write-Host "  Criei o arquivo fabrica\.env. Vou abri-lo no Bloco de Notas: cole as suas chaves, salve e feche." -ForegroundColor Yellow
    Write-Host "  Onde conseguir cada chave: docs\contas-e-chaves.md" -ForegroundColor Yellow
    Start-Process notepad.exe $envFile -Wait
} else {
    Write-Host "  [ok] fabrica\.env já existe (o conteúdo não é mostrado)" -ForegroundColor Green
}

# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "4) Animações (HyperFrames) e skills do Claude Code" -ForegroundColor Cyan
if (Tem "npx") {
    npx --yes $HyperFrames --version | Out-Null
    Write-Host "  [ok] HyperFrames pronto ($HyperFrames)" -ForegroundColor Green
    if (Pergunta "  Instalar as skills de terceiros no seu usuário do Claude Code (HyperFrames, ElevenLabs, video-use; recomendado)?") {
        npx --yes skills add heygen-com/hyperframes -g -a claude-code -s '*' -y
        npx --yes skills add elevenlabs/skills -g -a claude-code -s text-to-speech speech-to-text music sound-effects setup-api-key -y
        npx --yes skills add browser-use/video-use -g -a claude-code -y
        Write-Host "  [ok] skills instaladas em $env:USERPROFILE\.claude\skills" -ForegroundColor Green
    }
} else {
    Write-Host "  [!] Node.js (npx) não encontrado: as animações e as skills de terceiros ficam para depois." -ForegroundColor Red
}
if (-not (Tem "claude")) {
    if (Pergunta "  Instalar o Claude Code (a IA que planeja, edita e confere os vídeos com você)?") {
        Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression
        Atualiza-Path
    }
} else {
    Write-Host "  [ok] Claude Code já instalado" -ForegroundColor Green
}

# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "5) Pastas, planilha modelo e conferência" -ForegroundColor Cyan
Push-Location (Join-Path $Raiz "fabrica")
try {
    $env:PYTHONUTF8 = "1"
    & $venvPy -m kids_story_factory init
    & $venvPy -m kids_story_factory validate
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  [!] A conferência apontou algo acima (normalmente uma chave que falta no .env). Dá para usar o app mesmo assim." -ForegroundColor Yellow
    }
} finally { Pop-Location }

# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "Pronto!" -ForegroundColor Yellow
Write-Host "  - Abrir o app: dois cliques em 'Abrir app.bat' (http://localhost:8510)" -ForegroundColor Yellow
Write-Host "  - Usar com o Claude Code: abra um terminal nesta pasta e digite  claude" -ForegroundColor Yellow
Write-Host "  - Próximo passo: abra o MANUAL.html (dois cliques) para o passo a passo ilustrado" -ForegroundColor Yellow
Read-Host "Pressione Enter para fechar"
