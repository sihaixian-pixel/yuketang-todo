$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not (Test-Path "assets\app.ico")) {
    Write-Host "[1/5] Generating app icon..."
    uv run python scripts/make_icon.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Host "[1/5] App icon already exists."
}

Write-Host "[2/5] Building portable folder app (onedir) with PyInstaller..."
uv run pyinstaller --noconfirm --clean yuketang_todo.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "[3/5] Building standalone single-file exe (onefile) with PyInstaller..."
uv run pyinstaller --noconfirm yuketang_todo_onefile.spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$AppDir = Join-Path $Root "dist\雨课堂学习待办"
$ZipPath = Join-Path $Root "dist\YuketangTodo-Windows-x64.zip"
$OneFileExe = Join-Path $Root "dist\YuketangTodo-Windows-x64.exe"

Write-Host "[4/5] Copying default config and README into portable folder..."
Copy-Item -Path (Join-Path $Root "config.json") -Destination (Join-Path $AppDir "config.json") -Force
Copy-Item -Path (Join-Path $Root "README.md") -Destination (Join-Path $AppDir "README.md") -Force
if (Test-Path (Join-Path $AppDir "data")) {
    Remove-Item -Path (Join-Path $AppDir "data") -Recurse -Force
}

Write-Host "[5/5] Compressing portable archive..."
if (Test-Path $ZipPath) {
    Remove-Item -Path $ZipPath -Force
}
Compress-Archive -Path $AppDir -DestinationPath $ZipPath -CompressionLevel Optimal

$ZipMB = [Math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
$ExeMB = [Math]::Round((Get-Item $OneFileExe).Length / 1MB, 2)
Write-Host "Build complete!"
Write-Host "  Single-file exe : $OneFileExe ($ExeMB MB)"
Write-Host "  Portable exe    : $AppDir\雨课堂学习待办.exe"
Write-Host "  Release zip     : $ZipPath ($ZipMB MB)"
