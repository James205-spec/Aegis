# Baut den Ægis KI-Rechner für Windows: Programm (PyInstaller) und Installer (Inno Setup).
#
#   pwsh desktop/windows/build.ps1 -Version 0.31.0
#
# Ergebnis: dist/windows/Aegis-KI-Rechner-Setup-<Version>.exe (und der Programmordner dist/windows/Aegis-KI-Rechner).
# Braucht Python 3.11+ mit pyinstaller und pillow sowie Inno Setup 6 (ISCC.exe). Läuft in GitHub Actions
# (.github/workflows/windows-rechner.yml) auf windows-latest.
param(
  [Parameter(Mandatory = $true)][string]$Version
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Dist = Join-Path $Root 'dist\windows'
$Work = Join-Path $Root 'build\windows'
New-Item -ItemType Directory -Force -Path $Dist, $Work | Out-Null

Write-Host "Ægis KI-Rechner $Version"
python (Join-Path $PSScriptRoot 'make_icon.py') (Join-Path $Dist 'aegis.ico')
if ($LASTEXITCODE -ne 0) { throw 'Symbol konnte nicht erzeugt werden' }

# Versionsangabe für Datei-Eigenschaften (Rechtsklick → Details)
$parts = ($Version -split '\.') + @('0', '0', '0') | Select-Object -First 4
$tuple = ($parts -join ', ')
$versionFile = Join-Path $Work 'version.txt'
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($tuple), prodvers=($tuple), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040704b0', [
    StringStruct('CompanyName', 'Ægis'),
    StringStruct('FileDescription', 'Ægis KI-Rechner'),
    StringStruct('FileVersion', '$Version'),
    StringStruct('ProductName', 'Ægis KI-Rechner'),
    StringStruct('ProductVersion', '$Version'),
    StringStruct('OriginalFilename', 'Aegis-KI-Rechner.exe')])]),
    VarFileInfo([VarStruct('Translation', [0x0407, 1200])])]
)
"@ | Set-Content -Encoding UTF8 $versionFile

python -m PyInstaller --noconfirm --clean --onedir --windowed `
  --name 'Aegis-KI-Rechner' `
  --icon (Join-Path $Dist 'aegis.ico') `
  --version-file $versionFile `
  --distpath $Dist --workpath (Join-Path $Work 'pyi') --specpath $Work `
  --paths $Root `
  --hidden-import aegis.rechner.page --hidden-import aegis.rechner.training --hidden-import aegis.rechner.wache --hidden-import aegis.rechner.gguf `
  --add-data "$(Join-Path $Root 'aegis\finetune\cuda_worker.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\hf_laden.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\cuda_gross.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\cuda_weiter.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\vorzug.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\vorwissen.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\pausen.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\belohnung.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\cuda_belohnung.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\toolcalls.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\cuda_bild.py');." `
  --add-data "$(Join-Path $Root 'aegis\finetune\desktop_malen.py');." `
  --add-data "$(Join-Path $Root 'aegis\assets\fonts\IBMPlexSans-Regular.ttf');fonts" `
  --add-data "$(Join-Path $Root 'aegis\assets\fonts\IBMPlexSans-SemiBold.ttf');fonts" `
  --add-data "$(Join-Path $Root 'aegis\assets\fonts\DejaVuSans.ttf');fonts" `
  --exclude-module tkinter --exclude-module fastapi --exclude-module httpx --exclude-module pydantic `
  --exclude-module numpy --exclude-module sqlcipher3 --exclude-module cryptography `
  (Join-Path $PSScriptRoot 'rechner_main.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller fehlgeschlagen' }

$iscc = @(
  (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
  "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
  "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
  "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $iscc) {
  Write-Host 'Inno Setup fehlt – wird über Chocolatey installiert'
  choco install innosetup -y --no-progress | Out-Host
  $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
}
& $iscc "/DAppVersion=$Version" "/DRoot=$Root" (Join-Path $PSScriptRoot 'aegis-ki-rechner.iss')
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup fehlgeschlagen' }
Get-ChildItem $Dist -Filter 'Aegis-KI-Rechner-Setup-*.exe' | ForEach-Object { Write-Host "Fertig: $($_.FullName) ($([math]::Round($_.Length / 1MB, 1)) MB)" }
