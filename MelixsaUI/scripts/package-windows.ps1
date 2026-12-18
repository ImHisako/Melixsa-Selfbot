[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Destination,
    [string]$ExecutablePath = (Join-Path $PSScriptRoot '../src-tauri/target/release/melixsa-ui.exe')
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$executable = Get-Item -LiteralPath $ExecutablePath
if ($executable.PSIsContainer) {
    throw 'La build Tauri non ha prodotto un eseguibile Windows.'
}

$distribution = Join-Path $PSScriptRoot '../distribution'
$launcher = Join-Path $distribution 'Apri MelixsaUI.cmd'
$instructions = Join-Path $distribution 'LEGGIMI.txt'
foreach ($required in @($launcher, $instructions)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "File di distribuzione mancante: $required"
    }
}

$outputDirectory = [System.IO.Path]::GetFullPath($Destination)
New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
$outputExecutable = Join-Path $outputDirectory 'melixsa-ui.exe'
Copy-Item -LiteralPath $executable.FullName -Destination $outputExecutable
$binaries = @($outputExecutable)
$loader = Join-Path $executable.DirectoryName 'WebView2Loader.dll'
if (Test-Path -LiteralPath $loader -PathType Leaf) {
    $outputLoader = Join-Path $outputDirectory 'WebView2Loader.dll'
    Copy-Item -LiteralPath $loader -Destination $outputLoader
    $binaries += $outputLoader
}
Copy-Item -LiteralPath $launcher -Destination (Join-Path $outputDirectory 'Apri MelixsaUI.cmd')
Copy-Item -LiteralPath $instructions -Destination (Join-Path $outputDirectory 'LEGGIMI.txt')

$checksums = foreach ($binary in $binaries) {
    $hash = (Get-FileHash -LiteralPath $binary -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $(Split-Path -Leaf $binary)"
}
Set-Content -LiteralPath (Join-Path $outputDirectory 'SHA256SUMS.txt') -Value $checksums -Encoding utf8
Write-Output "Pacchetto Windows pronto: $outputDirectory"
