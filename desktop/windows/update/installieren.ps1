# Ægis-Update ohne Nachfrage installieren (seit 0.70.0).
#
# Läuft als geplante Aufgabe „\Aegis\Update installieren“ mit höchsten Rechten des angemeldeten Benutzers. Die Aufgabe
# legt der Installer an (aufgabe-einrichten.ps1) – dabei fragt Windows ein einziges Mal nach Administratorrechten,
# danach nie wieder. Das Geräte-Update (aegis/geraete_update.py) startet die Aufgabe mit „schtasks /Run“, nachdem es den
# neuen Installer gebaut hat.
#
# Dieses Skript liegt im Programmordner (nur Administratoren dürfen dort schreiben). Es installiert nur einen
# Ægis-Installer aus dem Update-Ordner des Benutzers (%LOCALAPPDATA%\Aegis\data\geraete-update) und schreibt das
# Ergebnis daneben.
$ErrorActionPreference = 'Stop'
$base = Join-Path $env:LOCALAPPDATA 'Aegis\data\geraete-update'
$request = Join-Path $base 'installieren.json'
$answer = Join-Path $base 'installieren-ergebnis.json'
$log = Join-Path $base 'installieren.log'

function Write-Log([string]$text) {
  try { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $text" | Out-File -FilePath $log -Append -Encoding UTF8 } catch { }
}
function Write-Answer([int]$code, [string]$text) {
  Set-Content -LiteralPath $answer -Value (ConvertTo-Json @{ code = $code; text = $text }) -Encoding UTF8
}

try {
  if (-not (Test-Path -LiteralPath $request)) { Write-Log 'Kein Auftrag'; exit 0 }
  $setup = [string]((Get-Content -LiteralPath $request -Raw | ConvertFrom-Json).setup)
  Remove-Item -LiteralPath $request -Force -ErrorAction SilentlyContinue
  $full = [System.IO.Path]::GetFullPath($setup)
  $root = [System.IO.Path]::GetFullPath($base).TrimEnd('\') + '\'
  # Nur ein Ægis-Installer aus dem eigenen Update-Ordner – nichts anderes wird mit erhöhten Rechten gestartet
  if (-not $full.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase) -or
      ([System.IO.Path]::GetFileName($full) -notmatch '^Aegis-Setup-[0-9][0-9A-Za-z.\-]*\.exe$') -or
      -not (Test-Path -LiteralPath $full -PathType Leaf)) {
    Write-Log "Abgelehnt: $setup"
    Write-Answer 2 'Installer liegt nicht im Update-Ordner von Ægis'
    exit 0
  }
  Write-Log "Installiere $full"
  # Protokoll des Installers immer an dieselbe Stelle im Update-Ordner (seit 0.71.1) – bricht er ab, steht dort, woran
  $setupLog = Join-Path $base 'setup.log'
  $p = Start-Process -FilePath $full -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', ('/LOG="' + $setupLog + '"') -Wait -PassThru
  Write-Log "Installer endete mit $($p.ExitCode)"
  Write-Answer $p.ExitCode 'fertig'
} catch {
  Write-Log "FEHLER: $_"
  try { Write-Answer 1 "$_" } catch { }
}
exit 0
