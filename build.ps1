$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path "assets\app.ico")) {
    Write-Host "[1/4] Generating app icon..."
    uv run python scripts/make_icon.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[1/4] App icon already exists."
}

Write-Host "[2/4] Building Windows portable app with PyInstaller..."
uv run pyinstaller --noconfirm --clean yuketang_todo.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$AppDir = Join-Path $Root "dist\雨课堂学习待办"
$ZipPath = Join-Path $Root "dist\YuketangTodo-Windows-x64.zip"

Write-Host "[3/4] Copying default config and README..."
Copy-Item -Path (Join-Path $Root "config.json") -Destination (Join-Path $AppDir "config.json") -Force
Copy-Item -Path (Join-Path $Root "README.md") -Destination (Join-Path $AppDir "README.md") -Force
if (Test-Path (Join-Path $AppDir "data")) {
    Remove-Item -Path (Join-Path $AppDir "data") -Recurse -Force
}

Write-Host "[4/4] Compressing portable archive..."
if (Test-Path $ZipPath) {
    Remove-Item -Path $ZipPath -Force
}
Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal

$SizeMB = [Math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
Write-Host "Build complete!"
Write-Host "  Portable exe : $AppDir\雨课堂学习待办.exe"
Write-Host "  Release zip  : $ZipPath ($SizeMB MB)"
