param([switch]$Offline, [switch]$NoSetup)
$ErrorActionPreference = 'Stop'
$Version = '1.3.0-beta.1'
$Base = "https://github.com/AxurionIT/gateway-cli/releases/download/v$Version"
$Temp = Join-Path ([IO.Path]::GetTempPath()) ('axurion-' + [guid]::NewGuid().ToString('N'))
$Root = if ($env:AXURION_HOME) { $env:AXURION_HOME } else { Join-Path $env:LOCALAPPDATA 'Axurion' }
$Runtime = 'axurion-runtime-windows-x64.exe'
function Get-AxurionAsset([string]$Name) {
    $Source = if ($PSScriptRoot) { Join-Path $PSScriptRoot "dist\$Name" }
    $Local = $Source -and (Test-Path -LiteralPath $Source)
    foreach ($File in @($Name, "$Name.sha256")) {
        $Target = Join-Path $Temp $File
        if ($Local) { Copy-Item -LiteralPath (Join-Path $PSScriptRoot "dist\$File") -Destination $Target }
        elseif ($Offline) { throw "Missing offline asset: $File" }
        else { Invoke-WebRequest -UseBasicParsing -Uri "$Base/$File" -OutFile $Target }
    }
    $Path = Join-Path $Temp $Name
    $Hash = ((Get-Content -LiteralPath "$Path.sha256" -Raw) -split '\s+')[0]
    $Hasher = [Security.Cryptography.SHA256]::Create()
    $Stream = [IO.File]::OpenRead($Path)
    try { $Actual = [BitConverter]::ToString($Hasher.ComputeHash($Stream)).Replace('-', '') }
    finally { $Stream.Dispose(); $Hasher.Dispose() }
    if ($Hash -notmatch '^[a-f0-9]{64}$' -or $Actual -ne $Hash) {
        throw "Invalid SHA-256: $Name"
    }
    return $Path
}
New-Item -ItemType Directory -Path $Temp | Out-Null
try {
    $Binary = Get-AxurionAsset $Runtime
    $Package = Get-AxurionAsset 'gateway-cli.pyz'
    $Dir = Join-Path $Root 'runtime'
    New-Item -ItemType Directory -Path $Dir -Force | Out-Null
    $Runner = Join-Path $Dir "axurion-$Version.exe"
    Copy-Item -LiteralPath $Binary -Destination $Runner -Force
    $InstallArgs = @('install', '--refresh-launcher')
    if ($Offline) { $InstallArgs += '--offline' }
    if (-not $NoSetup) { $InstallArgs += '--setup' }
    & $Runner $Package @InstallArgs
    if ($LASTEXITCODE -ne 0) { throw 'Axurion setup failed.' }
    $Bin = Join-Path $Root 'bin'
    if (($env:Path -split ';') -notcontains $Bin) { $env:Path = "$Bin;$env:Path" }
} finally {
    Remove-Item -LiteralPath $Temp -Recurse -Force -ErrorAction SilentlyContinue
}
