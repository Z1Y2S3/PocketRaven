param([string]$MakeNsis='makensis.exe',[switch]$SkipRust,[string]$OutputDir='artifacts')
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
Set-Location (Join-Path $PSScriptRoot '..')
$root=(Get-Location).Path
$OutputDir=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
$dist=Join-Path $OutputDir 'PocketRavenHost'
[void][System.IO.Directory]::CreateDirectory($OutputDir)
& npm.cmd --prefix web run build
if (!$SkipRust) { & cargo build --locked --release --manifest-path desktop/Cargo.toml }
& .venv/Scripts/python.exe -m PyInstaller --noconfirm --onedir --console --name PocketRavenHost --icon "$root/desktop/icons/icon.ico" --specpath .tooling --workpath .tooling/pack --distpath "$OutputDir" --paths "$root" --add-data "$root/web/dist:web/dist" --add-data "$root/host/voices.json:host" --add-data "$root/host/voice_packs.json:host" --add-data "$root/host/shortcuts.json:host" --add-data "$root/host/shortcuts:host/shortcuts" --add-data "$root/host/recognize.ps1:host" --add-data "$root/host/speech_render.py:host" --collect-all keyring --hidden-import keyring.backends.Windows --hidden-import uvicorn.logging --hidden-import uvicorn.protocols.http.h11_impl --hidden-import uvicorn.lifespan.on --log-level WARN run.py
Copy-Item -LiteralPath desktop/target/release/pocket-raven.exe -Destination (Join-Path $dist 'PocketRaven.exe')
Copy-Item -LiteralPath docs/使用说明.md -Destination $dist
$files=Get-ChildItem -LiteralPath $dist -Recurse -File
$dirs=Get-ChildItem -LiteralPath $dist -Recurse -Directory | Sort-Object FullName -Descending
$manifest=@(
    foreach ($file in $files) { 'Delete "$INSTDIR\' + $file.FullName.Substring($dist.Length+1) + '"' }
    foreach ($dir in $dirs) { 'RMDir "$INSTDIR\' + $dir.FullName.Substring($dist.Length+1) + '"' }
)
Set-Content -LiteralPath (Join-Path $OutputDir 'uninstall.nsh') -Value $manifest -Encoding utf8BOM
& $MakeNsis /V2 /INPUTCHARSET UTF8 "/DRAVEN_OUTPUT_DIR=$OutputDir" scripts/windows.nsi
Get-FileHash -LiteralPath (Join-Path $OutputDir 'PocketRaven-Setup.exe')
