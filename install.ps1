param([switch]$Offline, [switch]$NoSetup)
$ErrorActionPreference = 'Stop'
$Version = '1.2.0-beta.14'
$Base = "https://github.com/AxurionIT/gateway-cli/releases/download/v$Version"
function Find-Python {
    $Candidates = @()
    $Launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($Launcher) { $Candidates += ,@($Launcher.Source, '-3') }
    $Command = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($Command) { $Candidates += ,@($Command.Source) }
    $Candidates += ,@((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'))
    foreach ($Candidate in $Candidates) {
        if ($Candidate[0] -like '*WindowsApps*') { continue }
        if ($Candidate[0] -like '*\*' -and -not (Test-Path -LiteralPath $Candidate[0])) { continue }
        $Arguments = @($Candidate | Select-Object -Skip 1)
        & $Candidate[0] @Arguments -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>$null
        if ($LASTEXITCODE -eq 0) { return ,$Candidate }
    }
    return $null
}
$Selected = Find-Python
if (-not $Selected) {
    if ($Offline) { throw 'Python 3.11+ necessário no modo offline. Instale-o antes de continuar.' }
    $Winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $Winget) { throw 'Python 3.11+ necessário. Instale Python pelo site python.org e execute novamente; winget não está disponível.' }
    $Answer = Read-Host 'Python 3.11+ não encontrado. Instalar Python 3.13 com winget? [s/N]'
    if ($Answer -notmatch '^(s|sim|y|yes)$') { throw 'Instalação cancelada. Instale Python 3.11+ e execute novamente.' }
    & $Winget.Source install --id Python.Python.3.13 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements --disable-interactivity
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao instalar Python com winget. Instale Python 3.11+ e execute novamente.' }
    $Selected = Find-Python
    if (-not $Selected) { throw 'Python instalado, mas não localizado. Abra um novo PowerShell e execute novamente.' }
}
$Python = $Selected[0]
$Prefix = @($Selected | Select-Object -Skip 1)
$Temp = Join-Path ([IO.Path]::GetTempPath()) ('axurion-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $Temp | Out-Null
try {
    $Package = if ($PSScriptRoot) { Join-Path $PSScriptRoot 'dist/gateway-cli.pyz' } else { $null }
    if ($Package -and (Test-Path $Package)) { }
    elseif ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'scripts/build.py'))) {
        & $Python @Prefix (Join-Path $PSScriptRoot 'scripts/build.py')
        if ($LASTEXITCODE -ne 0) { throw 'Falha no build.' }
    } else {
        if ($Offline) { throw 'Modo offline requer distribuição local com dist/gateway-cli.pyz.' }
        $Package = Join-Path $Temp 'gateway-cli.pyz'
        $Checksum = Join-Path $Temp 'gateway-cli.pyz.sha256'
        Write-Host "Baixando Axurion Gateway CLI v$Version..."
        foreach ($Asset in @('gateway-cli.pyz', 'gateway-cli.pyz.sha256')) {
            & curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 120 "$Base/$Asset" -o (Join-Path $Temp $Asset)
            if ($LASTEXITCODE -ne 0) { throw "Falha no download: $Asset" }
        }
        $Expected = ((Get-Content -Raw $Checksum).Trim() -split '\s+')[0]
        $Actual = (Get-FileHash -Algorithm SHA256 $Package).Hash
        if ($Expected -notmatch '^[a-fA-F0-9]{64}$' -or $Actual -ne $Expected) { throw 'SHA-256 inválido: instalação interrompida.' }
        Write-Host 'SHA-256 verificado.'
    }
    $Venv = Join-Path $env:LOCALAPPDATA 'AxurionCliRuntime/venv'
    $VenvPython = Join-Path $Venv 'Scripts/python.exe'
    if ($Offline -and (Test-Path $VenvPython)) {
        & $VenvPython -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)'
        if ($LASTEXITCODE -eq 0) { $Python = $VenvPython; $Prefix = @() }
    }
    elseif (-not $Offline) {
        & $Python @Prefix -m venv $Venv
        if ($LASTEXITCODE -ne 0) { throw 'Falha na criação do ambiente Python.' }
        $Python = Join-Path $Venv 'Scripts/python.exe'
        $Prefix = @()
        & $Python -m pip install 'keyring>=25,<26'
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Keyring indisponível; será oferecida uma alternativa local.' }
    }
    $InstallArgs = @('install')
    $InstallArgs += '--refresh-launcher'
    if ($Offline) { $InstallArgs += '--offline' }
    if (-not $NoSetup) { $InstallArgs += '--setup' }
    & $Python @Prefix $Package @InstallArgs
    if ($LASTEXITCODE -ne 0) { throw 'Falha na instalação ou configuração.' }
} finally {
    Remove-Item -LiteralPath $Temp -Recurse -Force -ErrorAction SilentlyContinue
}
