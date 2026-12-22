; Installer für den Ægis KI-Rechner (Inno Setup 6). Gebaut von desktop/windows/build.ps1.
;
; Was der Installer macht
; - Programm nach „C:\Program Files\Aegis KI-Rechner“ (PyInstaller-Ordner, keine Python-Installation nötig).
; - Windows-Firewall: Port 11435 nur für das Programm, nur aus dem eigenen Netz (LocalSubnet) und aus Tailscale
;   (100.64.0.0/10). Ollama selbst bleibt auf 127.0.0.1 – aus dem Netz nicht erreichbar.
; - Auf Wunsch Ollama (offizieller Installer von ollama.com) für den angemeldeten Benutzer.
; - Autostart bei der Anmeldung (im Hintergrund) und Eintrag im Startmenü (öffnet die Statusseite).
; - Deinstallation entfernt Programm, Firewall-Regeln und Autostart (Ollama und Modelle bleiben).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Root
  #define Root "..\.."
#endif

[Setup]
AppId={{8C1E3B2A-5F7D-4E61-9B0A-AE915C0D7E11}
AppName={cm:AppTitle}
AppVersion={#AppVersion}
AppVerName={cm:AppTitle} {#AppVersion}
AppPublisher=Ægis
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Ægis AI computer – Installer
VersionInfoProductName=Ægis AI computer
DefaultDirName={autopf}\Aegis KI-Rechner
DefaultGroupName={cm:AppTitle}
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir={#Root}\dist\windows
OutputBaseFilename=Aegis-KI-Rechner-Setup-{#AppVersion}
SetupIconFile={#Root}\dist\windows\aegis.ico
UninstallDisplayIcon={app}\Aegis-KI-Rechner.exe
UninstallDisplayName={cm:AppTitle}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=force
RestartApplications=no

[Languages]
; The language of Windows decides; any other than German gets English (the first entry)
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Messages]
english.WelcomeLabel2=The Ægis AI computer turns this PC into the computer for Ægis: Mac app, iPhone and Pi use the local language models on this PC – for example with an NVIDIA graphics card.%n%nOllama runs the models and stays locked on this PC. Only devices you pair with a code may compute here.
german.WelcomeLabel2=Der Ægis KI-Rechner macht diesen PC zum Rechner für Ægis: Mac-App, iPhone und Pi nutzen die lokalen Sprachmodelle auf diesem PC – zum Beispiel mit einer NVIDIA-Grafikkarte.%n%nOllama führt die Modelle aus und bleibt auf diesem PC verschlossen. Nur Geräte, die Sie mit einem Code koppeln, dürfen hier rechnen.
english.FinishedLabel=Done. The AI computer now shows its address and pairing code in the browser.%n%nIn Ægis: Local AI → Add another computer → Ægis AI computer. You can open the status page at any time from the Start menu (“Ægis AI computer”).
german.FinishedLabel=Fertig. Der KI-Rechner zeigt jetzt im Browser Adresse und Kopplungscode.%n%nIn Ægis: Lokale KI → Weiteren Rechner hinzufügen → Ægis KI-Rechner. Die Statusseite öffnen Sie jederzeit über das Startmenü („Ægis KI-Rechner“).

[CustomMessages]
english.AppTitle=Ægis AI computer
german.AppTitle=Ægis KI-Rechner
english.GroupRuntime=Runtime for the models:
german.GroupRuntime=Laufzeit für die Modelle:
english.TaskOllama=Download and install Ollama (about 1 GB; skipped if Ollama is already installed)
german.TaskOllama=Ollama herunterladen und installieren (rund 1 GB; wird übersprungen, wenn Ollama schon installiert ist)
english.GroupStart=Start:
german.GroupStart=Start:
english.TaskAutostart=Start automatically in the background when signing in (recommended)
german.TaskAutostart=Beim Anmelden automatisch im Hintergrund starten (empfohlen)
english.OpenStatus=Open the status page with the pairing code
german.OpenStatus=Statusseite mit Kopplungscode öffnen
english.Uninstall=Uninstall Ægis AI computer
german.Uninstall=Ægis KI-Rechner deinstallieren
english.StartNow=Start the Ægis AI computer now (shows the pairing code)
german.StartNow=Ægis KI-Rechner jetzt starten (zeigt den Kopplungscode)
english.OllamaLoading=Downloading Ollama
german.OllamaLoading=Ollama wird geladen
english.OllamaSource=The runtime for the language models comes straight from ollama.com.
german.OllamaSource=Die Laufzeit für die Sprachmodelle kommt direkt von ollama.com.
english.OllamaInstalling=Installing Ollama …
german.OllamaInstalling=Ollama wird installiert …
english.OllamaNotLoaded=Ollama could not be downloaded: %1
german.OllamaNotLoaded=Ollama konnte nicht geladen werden: %1
english.Firewall=Setting up the Windows firewall …
german.Firewall=Windows-Firewall wird eingerichtet …
english.OllamaLater=The AI computer is installed anyway. Ollama can be installed later on its status page.
german.OllamaLater=Der KI-Rechner wird trotzdem installiert. Ollama lässt sich später auf seiner Statusseite installieren.
english.OllamaFailed=The installation of Ollama did not complete (code %1). It can be repeated on the status page of the AI computer.
german.OllamaFailed=Die Installation von Ollama ist nicht durchgelaufen (Code %1). Auf der Statusseite des KI-Rechners lässt sie sich wiederholen.

[Tasks]
Name: "ollama"; Description: "{cm:TaskOllama}"; GroupDescription: "{cm:GroupRuntime}"
Name: "autostart"; Description: "{cm:TaskAutostart}"; GroupDescription: "{cm:GroupStart}"

[Files]
Source: "{#Root}\dist\windows\Aegis-KI-Rechner\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{cm:AppTitle}"; Filename: "{app}\Aegis-KI-Rechner.exe"; Comment: "{cm:OpenStatus}"
Name: "{group}\{cm:Uninstall}"; Filename: "{uninstallexe}"
Name: "{commonstartup}\{cm:AppTitle}"; Filename: "{app}\Aegis-KI-Rechner.exe"; Parameters: "--hintergrund"; Tasks: autostart

[Run]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Aegis KI-Rechner"""; Flags: runhidden; StatusMsg: "{cm:Firewall}"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Aegis KI-Rechner"" dir=in action=allow program=""{app}\Aegis-KI-Rechner.exe"" protocol=TCP localport=11435 remoteip=LocalSubnet profile=private,domain"; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Aegis KI-Rechner"" dir=in action=allow program=""{app}\Aegis-KI-Rechner.exe"" protocol=TCP localport=11435 remoteip=100.64.0.0/10 profile=any"; Flags: runhidden
Filename: "{app}\Aegis-KI-Rechner.exe"; Description: "{cm:StartNow}"; Flags: nowait postinstall runasoriginaluser skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM Aegis-KI-Rechner.exe"; Flags: runhidden; RunOnceId: "Beenden"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Aegis KI-Rechner"""; Flags: runhidden; RunOnceId: "Firewall"

[Code]
var
  DownloadPage: TDownloadWizardPage;
  OllamaDownloaded: Boolean;

function OllamaInstalled(): Boolean;
var
  Code: Integer;
begin
  { Ollama installiert sich je Benutzer – darum als der angemeldete Benutzer nachsehen, nicht als Administrator }
  Result := ExecAsOriginalUser(ExpandConstant('{cmd}'),
    '/C if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (exit 0) else (exit 1)',
    '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(CustomMessage('OllamaLoading'), CustomMessage('OllamaSource'), nil);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { Ein laufender KI-Rechner (Update) wird beendet, damit seine Dateien ersetzt werden können }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Aegis-KI-Rechner.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpReady) and WizardIsTaskSelected('ollama') and not OllamaInstalled() then begin
    DownloadPage.Clear;
    DownloadPage.Add('https://ollama.com/download/OllamaSetup.exe', 'OllamaSetup.exe', '');
    DownloadPage.Show;
    try
      try
        DownloadPage.Download;
        OllamaDownloaded := True;
      except
        if not DownloadPage.AbortedByUser then
          SuppressibleMsgBox(FmtMessage(CustomMessage('OllamaNotLoaded'), [GetExceptionMessage]) + #13#10#13#10 +
            CustomMessage('OllamaLater'),
            mbError, MB_OK, IDOK);
      end;
    finally
      DownloadPage.Hide;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  if (CurStep = ssPostInstall) and OllamaDownloaded then begin
    WizardForm.StatusLabel.Caption := CustomMessage('OllamaInstalling');
    if not ExecAsOriginalUser(ExpandConstant('{tmp}\OllamaSetup.exe'), '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '',
                              SW_SHOW, ewWaitUntilTerminated, Code) or (Code <> 0) then
      SuppressibleMsgBox(FmtMessage(CustomMessage('OllamaFailed'), [IntToStr(Code)]), mbError, MB_OK, IDOK);
  end;
end;
