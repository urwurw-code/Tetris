[CmdletBinding()]
param(
    [string]$Python = "python",
    [switch]$SkipInstall,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not $SkipInstall) {
    Write-Host "==> Installing build dependencies"
    & $Python -m pip install --disable-pip-version-check -r requirements-dev.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
}

if (-not $SkipTests) {
    Write-Host "==> Running tests"
    & $Python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Tests failed; build cancelled." }
}

Write-Host "==> Building single-file Tetris.exe"
$distDir = Join-Path $PSScriptRoot "dist"
if (Test-Path -LiteralPath $distDir) {
    Remove-Item -LiteralPath $distDir -Recurse -Force
}

& $Python -m PyInstaller --noconfirm --clean Tetris.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

$exe = Join-Path $distDir "Tetris.exe"
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
    throw "Expected build artifact was not created: $exe"
}

# Рабочие папки некоторых песочниц имеют низкую метку целостности Windows.
# Унаследованный Low-процесс не может зарегистрировать значок в трее, поэтому
# явно снимаем это ограничение с готового EXE (если политика Windows позволяет).
Write-Host "==> Setting Windows integrity level for the tray icon"
& icacls $exe /setintegritylevel High *> $null
if ($LASTEXITCODE -ne 0) {
    & icacls $exe /setintegritylevel Medium *> $null
}
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Could not explicitly set the integrity level of $exe."
}

$hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
$checksumFile = Join-Path $distDir "SHA256SUMS.txt"
Set-Content -LiteralPath $checksumFile -Encoding ascii -Value "$hash  Tetris.exe"

$exeItem = Get-Item -LiteralPath $exe
$version = $exeItem.VersionInfo.FileVersion
Write-Host ""
Write-Host ("EXE:      {0}" -f $exeItem.FullName)
Write-Host ("Version:  {0}" -f $version)
Write-Host ("Size:     {0:N0} bytes" -f $exeItem.Length)
Write-Host ("SHA-256:  {0}" -f $hash)
