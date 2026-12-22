# Richtet die geplante Aufgabe „\Aegis\Update installieren“ ein (seit 0.70.0). Der Installer ruft das Skript mit
# Administratorrechten auf – danach installiert Ægis seine Updates, ohne jedes Mal nach Rechten zu fragen
# (Benutzerkontensteuerung). Die Aufgabe hat keinen Zeitplan: Nur das Geräte-Update startet sie, nach einem fertigen
# Bau (installieren.ps1 prüft, dass es wirklich ein Ægis-Installer aus dem eigenen Update-Ordner ist).
param([Parameter(Mandatory = $true)][string]$App)
$ErrorActionPreference = 'Stop'
try {
  $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
  $script = Join-Path $App 'update\installieren.ps1'
  $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $action = New-ScheduledTaskAction -Execute $shell `
    -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
  $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
  $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
  Register-ScheduledTask -TaskPath '\Aegis\' -TaskName 'Update installieren' -Action $action -Principal $principal `
    -Settings $settings -Description 'Ægis: fertig gebaute Updates ohne Nachfrage installieren' -Force | Out-Null
  exit 0
} catch {
  Write-Host "FEHLER: $_"
  exit 1
}
