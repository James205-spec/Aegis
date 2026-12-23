; Installer für Ægis als Windows-App (Inno Setup 6). Gebaut von desktop/windows/build-app.ps1.
;
; Was der Installer macht
; - Ægis nach „C:\Program Files\Aegis“: eigene Python-Laufzeit mit allen Paketen, keine Python-Installation nötig.
; - Startmenü (und auf Wunsch Desktop): „Ægis“ öffnet die App in einem eigenen Fenster (Microsoft Edge, eigenes
;   Profil). Das Backend lauscht nur auf 127.0.0.1 und endet mit dem Fenster – kein offener Port.
; - Daten je Benutzer unter %LOCALAPPDATA%\Aegis (jede Datenbank AES-256-verschlüsselt).
; - Der Ægis KI-Rechner ist eingebaut (seit 0.40.0, kein eigenes Programm mehr): Ægis startet ihn selbst, ein- und
;   ausschalten unter Einstellungen → KI-Rechner. Ist er an, läuft Ægis nach dem Schließen des Fensters unsichtbar
;   weiter und startet beim Anmelden ohne Fenster (HKCU\…\Run, setzt die App): Der PC bleibt für Mac, Pi und iPhone
;   erreichbar. Der KI-Rechner selbst läuft mit der Python-Laufzeit der App (pythonw.exe, Port 11435). Der Installer
;   richtet dafür die Firewall ein (nur Heimnetz und Tailscale) und lädt auf Wunsch Ollama.
; - Ollama (seit 0.85.0 ausdrücklich, 2026-12-15): Die Aufgabe
;   „Ollama“ ist vorausgewählt. Der Installer lädt den offiziellen OllamaSetup.exe von ollama.com, installiert ihn still
;   für den angemeldeten Benutzer und startet Ollama gleich – Hardware-Check und Modellordner (Labor) können danach
;   sofort Modelle laden. Fehlt Ollama trotzdem (abgewählt, kein Internet), installiert Labor → Modellordner es nach.
; - Ein früher getrennt installierter „Ægis KI-Rechner“ wird still deinstalliert – seine Daten (Kennung, Kopplungen,
;   Trainingswerkzeuge unter %LOCALAPPDATA%\Aegis KI-Rechner) übernimmt der eingebaute.
; - Updates ohne Nachfrage (seit 0.70.0): Der Installer legt die geplante Aufgabe „\Aegis\Update installieren“ an
;   (höchste Rechte des angemeldeten Benutzers, kein Zeitplan). Ægis startet sie nach einem fertigen Selbst-Bau, statt
;   jedes Mal per Benutzerkontensteuerung nachzufragen (desktop\windows\update\installieren.ps1).
; - Merker {app}\INSTALLIERT (seit 0.71.1): „laeuft“ während der Installation, danach der installierte Stand. So
;   erkennt Ægis einen mittendrin abgebrochenen Installer und repariert sich (aegis/geraete_update.py).
; - Deinstallation entfernt das Programm, die Firewall-Regel, die geplanten Aufgaben und den Autostart; die Daten bleiben
;   (%LOCALAPPDATA%\Aegis und %LOCALAPPDATA%\Aegis KI-Rechner).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Root
  #define Root "..\.."
#endif

[Setup]
AppId={{4F2D9A61-7C3B-4B8E-A1D5-3E6F0B9C2A47}
AppName=Ægis
AppVersion={#AppVersion}
AppVerName=Ægis {#AppVersion}
AppPublisher=Ægis
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Ægis – Installer
DefaultDirName={autopf}\Aegis
DefaultGroupName=Ægis
DisableProgramGroupPage=yes
DisableDirPage=auto
OutputDir={#Root}\dist\windows
OutputBaseFilename=Aegis-Setup-{#AppVersion}
SetupIconFile={#Root}\dist\windows\aegis.ico
UninstallDisplayIcon={app}\aegis.ico
UninstallDisplayName=Ægis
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
english.WelcomeLabel2=Ægis runs on this PC as an app – as on the Mac: chat, knowledge bases, research, fine-tuning and everything else, with your data encrypted on this PC. If you like, Ægis syncs with the Raspberry Pi.%n%nThe AI computer is built in: Mac, Pi and iPhone use the models and the graphics card of this PC. Switch it on and off under Settings → AI computer.
german.WelcomeLabel2=Ægis läuft auf diesem PC als App – wie auf dem Mac: Chat, Wissensdatenbanken, Recherche, Feintuning und alles andere, mit Ihren Daten verschlüsselt auf diesem PC. Mit dem Raspberry Pi gleicht Ægis sich auf Wunsch ab.%n%nDer KI-Rechner ist eingebaut: Mac, Pi und iPhone nutzen die Modelle und die Grafikkarte dieses PCs. Ein- und ausschalten unter Einstellungen → KI-Rechner.
english.FinishedLabel=Done. Open Ægis from the Start menu (“Ægis”).%n%nOn the first start you create the administrator account – or you pair the PC with your Pi under Settings → Server & sync and take over its data. You find the AI computer under Settings → AI computer.
german.FinishedLabel=Fertig. Ægis öffnen Sie über das Startmenü („Ægis“).%n%nBeim ersten Start legen Sie das Administrator-Konto an – oder Sie koppeln den PC unter Einstellungen → Abgleich mit Ihrem Pi und übernehmen dessen Stand. Den KI-Rechner finden Sie unter Einstellungen → KI-Rechner.

[CustomMessages]
english.TaskGroup=In addition:
german.TaskGroup=Dazu:
english.TaskOllama=Download, install and start Ollama (about 1 GB from ollama.com; runs the local AI models and downloads them – skipped if already there)
german.TaskOllama=Ollama herunterladen, installieren und starten (rund 1 GB von ollama.com; führt die lokalen KI-Modelle aus und lädt sie herunter – wird übersprungen, wenn schon vorhanden)
english.TaskDesktop=Icon on the desktop
german.TaskDesktop=Symbol auf dem Desktop
english.OpenAegis=Open Ægis
german.OpenAegis=Ægis öffnen
english.LogName=Ægis log
german.LogName=Ægis-Protokoll
english.LogHint=Log of Ægis (for troubleshooting)
german.LogHint=Protokoll von Ægis (für die Fehlersuche)
english.Uninstall=Uninstall Ægis
german.Uninstall=Ægis deinstallieren
english.QuietUpdates=Setting up updates without a prompt …
german.QuietUpdates=Updates ohne Nachfrage werden eingerichtet …
english.OpenNow=Open Ægis now
german.OpenNow=Ægis jetzt öffnen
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
english.OllamaLater=Ægis is installed anyway. Ollama can be installed later under Lab → Model folder.
german.OllamaLater=Ægis wird trotzdem installiert. Ollama lässt sich später unter Labor → Modellordner installieren.
english.OllamaFailed=The installation of Ollama did not complete (code %1). It can be repeated under Lab → Model folder.
german.OllamaFailed=Die Installation von Ollama ist nicht durchgelaufen (Code %1). Unter Labor → Modellordner lässt sie sich wiederholen.

[Tasks]
Name: "ollama"; Description: "{cm:TaskOllama}"; GroupDescription: "{cm:TaskGroup}"
Name: "desktopicon"; Description: "{cm:TaskDesktop}"; GroupDescription: "{cm:TaskGroup}"; Flags: unchecked

[Files]
Source: "{#Root}\dist\windows\Aegis-App\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Root}\desktop\windows\update\*.ps1"; DestDir: "{app}\update"; Flags: ignoreversion

[Icons]
Name: "{group}\Ægis"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m aegis.windows_app"; WorkingDir: "{app}"; IconFilename: "{app}\aegis.ico"; Comment: "{cm:OpenAegis}"
Name: "{group}\{cm:LogName}"; Filename: "{localappdata}\Aegis\logs"; Comment: "{cm:LogHint}"
Name: "{group}\{cm:Uninstall}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Ægis"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m aegis.windows_app"; WorkingDir: "{app}"; IconFilename: "{app}\aegis.ico"; Tasks: desktopicon

[Registry]
; Den Autostart des KI-Rechners legt die App an (Einstellungen → KI-Rechner); beim Deinstallieren verschwindet er
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Aegis KI-Rechner"; ValueType: none; Flags: uninsdeletevalue dontcreatekey

[Run]
; Firewall für den eingebauten KI-Rechner: nur pythonw.exe der App, nur Port 11435, nur Heimnetz und Tailscale
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Aegis KI-Rechner (App)"""; Flags: runhidden; StatusMsg: "{cm:Firewall}"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Aegis KI-Rechner (App)"" dir=in action=allow program=""{app}\python\pythonw.exe"" protocol=TCP localport=11435 remoteip=LocalSubnet profile=private,domain"; Flags: runhidden
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Aegis KI-Rechner (App)"" dir=in action=allow program=""{app}\python\pythonw.exe"" protocol=TCP localport=11435 remoteip=100.64.0.0/10 profile=any"; Flags: runhidden
; Sandbox for programs of the AI team (aegis/sandbox_windows.py): containers may read the Python runtime. Below
; C:\Program Files that is so anyway; in a folder of one's own choice only the installer has the right to allow it
Filename: "{sys}\icacls.exe"; Parameters: """{app}\python"" /grant ""*S-1-15-2-1:(OI)(CI)RX"" /q"; Flags: runhidden
; Updates ohne Nachfrage: geplante Aufgabe mit den Rechten dieser Installation (nur einmal hier nachgefragt)
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ""{app}\update\aufgabe-einrichten.ps1"" -App ""{app}"""; Flags: runhidden; StatusMsg: "{cm:QuietUpdates}"
; Nach einer Installation von Hand läuft Ægis (ohne Fenster) samt KI-Rechner gleich wieder, wenn er eingeschaltet ist
; (Autostart). Nicht bei einer stillen Installation (seit 0.72.1): Die kommt vom Geräte-Update, dessen Tauschskript Ægis
; selbst neu startet – mit Fenster, wenn eins offen war. Lief der Installer über die geplante Aufgabe oder „RunAs“, ist
; der „ursprüngliche Benutzer“ schon der mit Administratorrechten: Ægis lief dann mit vollen Rechten unsichtbar und kam
; dem Neustart des Tauschskripts zuvor – nach dem Update auf 0.72.0 erschien so kein Fenster (9.12.2026).
Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m aegis.windows_app --hintergrund"; WorkingDir: "{app}"; Flags: nowait runasoriginaluser runhidden; Check: RechnerAutostart and not WizardSilent
Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m aegis.windows_app"; WorkingDir: "{app}"; Description: "{cm:OpenNow}"; Flags: nowait postinstall runasoriginaluser skipifsilent

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -Command ""Get-Process | Where-Object {{ $_.Path -like '{app}\*' } | Stop-Process -Force"""; Flags: runhidden; RunOnceId: "Beenden"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Aegis KI-Rechner (App)"""; Flags: runhidden; RunOnceId: "Firewall"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""\Aegis\Update installieren"""; Flags: runhidden; RunOnceId: "AufgabeInstallieren"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /F /TN ""\Aegis\Updates pruefen"""; Flags: runhidden; RunOnceId: "AufgabePruefen"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: files; Name: "{app}\INSTALLIERT"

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

procedure StartOllama;
var
  Code: Integer;
begin
  { Still installiert startet Ollama nicht von selbst – die Tray-App gleich als angemeldeter Benutzer starten, damit
    Ægis beim ersten Öffnen schon Modelle laden kann }
  ExecAsOriginalUser(ExpandConstant('{cmd}'),
    '/C if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"',
    '', SW_HIDE, ewNoWait, Code);
end;

function RechnerAutostart(): Boolean;
begin
  Result := RegValueExists(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Aegis KI-Rechner');
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(CustomMessage('OllamaLoading'), CustomMessage('OllamaSource'), nil);
end;

procedure RemoveSeparateRechner;
var
  Code: Integer;
  Uninstaller: String;
begin
  { Der KI-Rechner war bis 0.39 ein eigenes Programm. Jetzt ist er eingebaut: das alte still entfernen. Dessen
    Deinstallation lässt die Daten unter %LOCALAPPDATA%\Aegis KI-Rechner stehen – Kennung und Kopplungen bleiben. }
  Uninstaller := ExpandConstant('{autopf}\Aegis KI-Rechner\unins000.exe');
  if FileExists(Uninstaller) then
    Exec(Uninstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM Aegis-KI-Rechner.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

procedure WriteInstalledMarker(Text: String);
begin
  (* Programmordner\INSTALLIERT (seit 0.71.1): „laeuft“ vor dem Kopieren, am Ende der installierte Stand. Bricht der
     Installer mittendrin ab, nimmt Inno Setup nur die neu angelegten Dateien zurück – die ersetzten bleiben neu, auch
     aegis\STAND. Am Merker erkennt Ægis die halbe Installation (startet nicht, solange „laeuft“ frisch ist, und
     installiert den Stand neu) – siehe aegis/geraete_update.py, „Abgebrochene Installation“. *)
  ForceDirectories(ExpandConstant('{app}'));
  SaveStringToFile(ExpandConstant('{app}\INSTALLIERT'), Text, False);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  RemoveSeparateRechner;
  { Ein offenes Ægis und sein KI-Rechner (Update) werden beendet, damit die Dateien ersetzt werden können – die
    Daten bleiben. Erst weiter, wenn sie wirklich weg sind: Ein Prozess, der noch endet, hält seine Dateien offen,
    und der Installer bräche beim Ersetzen ab (Exit-Code 5, 9.12.2026). }
  WriteInstalledMarker('laeuft');
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -Command "Get-Process | Where-Object { $_.Path -like ''' + ExpandConstant('{app}') + '\*'' } | ' +
    'ForEach-Object { $_.Kill(); $null = $_.WaitForExit(15000) }; Start-Sleep -Seconds 2"',
    '', SW_HIDE, ewWaitUntilTerminated, Code);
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
  Stand: AnsiString;
begin
  if CurStep = ssPostInstall then begin
    { Alle Dateien sind da: den installierten Stand als Merker (ohne aegis\STAND, etwa bei einem Bau aus dem Git-Klon,
      nur „fertig“) }
    if LoadStringFromFile(ExpandConstant('{app}\python\Lib\site-packages\aegis\STAND'), Stand) and (Trim(String(Stand)) <> '') then
      WriteInstalledMarker(Trim(String(Stand)))
    else
      WriteInstalledMarker('fertig {#AppVersion}');
  end;
  if (CurStep = ssPostInstall) and OllamaDownloaded then begin
    WizardForm.StatusLabel.Caption := CustomMessage('OllamaInstalling');
    if not ExecAsOriginalUser(ExpandConstant('{tmp}\OllamaSetup.exe'), '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '',
                              SW_SHOW, ewWaitUntilTerminated, Code) or (Code <> 0) then
      SuppressibleMsgBox(FmtMessage(CustomMessage('OllamaFailed'), [IntToStr(Code)]), mbError, MB_OK, IDOK)
    else
      StartOllama;
  end;
end;
