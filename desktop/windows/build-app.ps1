# Builds Ægis as a Windows app: a Python of its own (python-build-standalone, checksum verified), all packages, the
# Ægis backend and the installer Aegis-Setup-<version>.exe (Inno Setup). The AI computer is built in
# (aegis.rechner, since 0.40.0) – no separate program is needed. If Inno Setup is missing, the script fetches it itself
# (checksum verified, only for the signed-in user, without administrator rights).
#
#   powershell -ExecutionPolicy Bypass -File desktop/windows/build-app.ps1     # version from aegis/__init__.py
#   pwsh desktop/windows/build-app.ps1 -Version 0.157.0
#
# Runs in GitHub Actions (.github/workflows/windows-rechner.yml) on windows-latest and when the PC builds itself
# (aegis/geraete_update.py starts it in Windows PowerShell 5.1, output redirected to the log bau.log).
param(
  [string]$Version = ''
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # the progress bar makes Invoke-WebRequest very slow in 5.1
# Last line of the log: what went wrong (Ægis shows it under Settings → Updates)
trap { Write-Host "ERROR: $($_.Exception.Message)"; exit 1 }

# Programs (Python, pip, tar, Inno Setup) write warnings to stderr. Windows PowerShell 5.1 turns them into errors as
# soon as the output is redirected – with 'Stop' the build then ended although the program had succeeded (e.g. at the
# expected warning about a wrong pairing code in the self-test of the AI computer). So every program runs through
# Invoke-Native: the output goes into the log as text, only the exit code decides about success.
function Invoke-Native {
  param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Fehler,
    [Parameter(Mandatory = $true, Position = 1)][scriptblock]$Befehl,
    [int]$HoechsterErfolg = 0,
    [switch]$Still,
    [switch]$OhneExitCode
  )
  $vorher = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $global:LASTEXITCODE = 0
    & $Befehl 2>&1 | ForEach-Object { if (-not $Still) { Write-Host "$_" } }
    $code = $global:LASTEXITCODE
  } finally {
    $ErrorActionPreference = $vorher
  }
  if (-not $OhneExitCode -and ($code -lt 0 -or $code -gt $HoechsterErfolg)) { throw "$Fehler (exit code $code)" }
}
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Version) {
  $match = Select-String -Path (Join-Path $Root 'aegis\__init__.py') -Pattern '^__version__ = "([^"]+)"' | Select-Object -First 1
  if (-not $match) { throw 'Version not found (aegis\__init__.py)' }
  $Version = $match.Matches[0].Groups[1].Value
}
$Dist = Join-Path $Root 'dist\windows'
$App = Join-Path $Dist 'Aegis-App'
# When the PC builds itself from the state of the Pi (aegis/geraete_update.py) the cache is kept between versions
$Cache = if ($env:AEGIS_WIN_CACHE) { $env:AEGIS_WIN_CACHE } else { Join-Path $Root 'build\windows\cache' }
New-Item -ItemType Directory -Force -Path $Dist, $Cache | Out-Null
if (Test-Path $App) { Remove-Item -Recurse -Force $App }
New-Item -ItemType Directory -Force -Path $App | Out-Null

# The same Python runtime as the Mac app (desktop/macos/build.sh), only for Windows
$PyRelease = '20261026'
$PyVersion = '3.12.16'
$Tarball = "cpython-$PyVersion+$PyRelease-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
$BaseUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PyRelease"
$TarPath = Join-Path $Cache $Tarball
$InnoVersion = '6.7.0'
$InnoSha256 = 'f45c7d68d1e660cf13877ec36738a5179ce72a33414f9959d35e99b68c52a697'
$SumsPath = Join-Path $Cache "SHA256SUMS-$PyRelease"

Write-Host "Ægis $Version for Windows"
Write-Host '> Embedding Python'
if (-not (Test-Path $SumsPath)) { Invoke-WebRequest -Uri "$BaseUrl/SHA256SUMS" -OutFile $SumsPath }
if (-not (Test-Path $TarPath)) { Invoke-WebRequest -Uri "$BaseUrl/$($Tarball -replace '\+', '%2B')" -OutFile $TarPath }
$line = Get-Content $SumsPath | Where-Object { $_ -match ([regex]::Escape($Tarball) + '$') } | Select-Object -First 1
$expected = if ($line) { ($line -split '\s+')[0].ToLower() } else { '' }
$actual = (Get-FileHash -Algorithm SHA256 $TarPath).Hash.ToLower()
if (-not $expected -or $expected -ne $actual) { Remove-Item $TarPath; throw "The checksum of the Python runtime is wrong ($actual)" }
Invoke-Native 'Python could not be unpacked' { tar -xzf $TarPath -C $App }
$Py = Join-Path $App 'python\python.exe'
$Site = (& $Py -c "import sysconfig; print(sysconfig.get_paths()['purelib'])").Trim()
$Stdlib = (& $Py -c "import sysconfig; print(sysconfig.get_paths()['stdlib'])").Trim()

Write-Host '> Installing dependencies'
Invoke-Native 'pip install failed' {
  & $Py -m pip install --quiet --disable-pip-version-check --no-cache-dir --only-binary=:all: --no-compile `
    --no-warn-script-location -r (Join-Path $Root 'requirements.txt')
}

# The icon (aegis.ico) is neither in the repository nor in the source archive of the Pi – it is made here from the
# Mac icon, with the Pillow of the embedded runtime. Only build.ps1 (GitHub Actions) used to create it; when the PC
# built itself it was missing and the build stopped while copying.
Write-Host '> Creating the icon'
$Icon = Join-Path $Dist 'aegis.ico'
Invoke-Native 'The icon (aegis.ico) could not be created' { & $Py -I -B (Join-Path $PSScriptRoot 'make_icon.py') $Icon }
if (-not (Test-Path $Icon)) { throw 'The icon (aegis.ico) could not be created' }

Write-Host '> Embedding the Ægis backend'
# robocopy: 0–7 means success (1 = files copied), from 8 on something went wrong
Invoke-Native 'robocopy failed' -HoechsterErfolg 7 -Still {
  robocopy (Join-Path $Root 'aegis') (Join-Path $Site 'aegis') /E /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP
}

# Built from a clone there is no aegis\STAND yet – without it Ægis would not know what it is made of
Invoke-Native 'The state could not be recorded' { & $Py -I -B (Join-Path $Root 'desktop\stand.py') $Root (Join-Path $Site 'aegis\STAND') }

Write-Host '> Tidying up and precompiling'
Invoke-Native 'pip could not be removed' -Still -OhneExitCode { & $Py -m pip uninstall --quiet --yes pip }
foreach ($dir in 'test', 'idlelib', 'tkinter', 'turtledemo', 'lib2to3', 'pydoc_data') {
  $path = Join-Path $Stdlib $dir
  if (Test-Path $path) { Remove-Item -Recurse -Force $path }
}
foreach ($dir in (Join-Path $App 'python\tcl'), (Join-Path $App 'python\include'), (Join-Path $Site 'watchfiles')) {
  if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
}
Get-ChildItem -Path (Join-Path $App 'python') -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
Invoke-Native 'Precompiling failed' -Still -OhneExitCode {
  & $Py -I -m compileall -q -j 0 --invalidation-mode unchecked-hash $Stdlib $Site
}

Write-Host '> Self-test of the embedded runtime'
$check = @'
import sqlcipher3, aegis, aegis.windows_app
from aegis.app import create_app  # noqa: F401 – all modules can be imported
connection = sqlcipher3.connect(":memory:")
version = connection.execute("PRAGMA cipher_version").fetchone()[0]
assert version.startswith("4."), version
print(f"  Ægis {aegis.__version__}, SQLCipher {version} (AES-256)")
'@
Invoke-Native 'The self-test of the runtime failed' { $check | & $Py -I -B - }
Write-Host '> Self-test of the built-in AI computer'
$rechnerTest = Join-Path $Dist 'rechner-selbsttest.json'
# The self-test tries a wrong pairing code on purpose – the warning about it on stderr is not an error
try {
  Invoke-Native 'The self-test of the AI computer failed' { & $Py -I -B -m aegis.rechner --selbsttest $rechnerTest }
} catch {
  Get-Content $rechnerTest -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
  throw
}
Copy-Item $Icon (Join-Path $App 'aegis.ico')

Write-Host '> Installer'
function Find-InnoSetup {
  @(
    (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
  ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
}
$iscc = Find-InnoSetup
if (-not $iscc) {
  # Whoever got Ægis as a finished installer has no Inno Setup, and without it no update could ever be built.
  # Official release, checksum pinned; /CURRENTUSER installs into the user's own folder without administrator rights.
  Write-Host '> Fetching Inno Setup'
  $innoSetup = Join-Path $Cache "innosetup-$InnoVersion.exe"
  if (-not (Test-Path $innoSetup)) {
    Invoke-WebRequest -UseBasicParsing -OutFile $innoSetup `
      -Uri "https://github.com/jrsoftware/issrc/releases/download/is-$($InnoVersion -replace '\.', '_')/innosetup-$InnoVersion.exe"
  }
  if ((Get-FileHash -Algorithm SHA256 $innoSetup).Hash.ToLower() -ne $InnoSha256) {
    Remove-Item $innoSetup
    throw 'The checksum of Inno Setup does not match'
  }
  $setup = Start-Process -FilePath $innoSetup -Wait -PassThru `
    -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CURRENTUSER', '/NOICONS'
  $iscc = Find-InnoSetup
  if (-not $iscc) { throw "Inno Setup could not be installed (code $($setup.ExitCode)) – please do it by hand: winget install JRSoftware.InnoSetup" }
}
Invoke-Native 'Inno Setup failed' { & $iscc "/DAppVersion=$Version" "/DRoot=$Root" (Join-Path $PSScriptRoot 'aegis-windows.iss') }
Get-ChildItem $Dist -Filter 'Aegis-Setup-*.exe' | ForEach-Object { Write-Host "Done: $($_.FullName) ($([math]::Round($_.Length / 1MB, 1)) MB)" }
exit 0
