; The Windows installer of Enkefalos IQ. Needs Inno Setup 6.7 or later.
; Build: ISCC /DAppVersion=0.1.0 /DDistDir=<path to dist\Enkefalos IQ> /DOutDir=<output folder> packaging\installer.iss
; DistDir is the PyInstaller output with llama.cpp\bin and llama.cpp\src already put in it.
;
; The look follows the app: its page colours (light #E7E5E1, dark #0E0D0C), a white or near-black card on the left
; with the logo standing on its shadow, Inter in the picture. It follows Windows' light or dark setting.

#ifndef AppVersion
  #define AppVersion "0.1.9"
#endif
#ifndef DistDir
  #define DistDir "..\dist\Enkefalos IQ"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif
#define AppName "Enkefalos IQ"
#define AppExe "Enkefalos IQ.exe"

[Setup]
AppId={{F528ECFF-A267-4DB1-B678-66CF7A62061F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Enkefalos Solutions
AppPublisherURL=https://iq.enkefalos.co.uk
AppSupportURL=https://iq.enkefalos.co.uk
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
; one user, no administrator rights needed; the user can choose all users instead
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DisableProgramGroupPage=yes
; the welcome and finish pages carry the logo panel (Inno Setup 6 hides the welcome page unless told)
DisableWelcomePage=no
DisableDirPage=auto
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir={#OutDir}
OutputBaseFilename=Enkefalos-IQ-Setup
SetupIconFile=enkefalos-iq.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
CloseApplications=yes
RestartApplications=no

; ---- look ----
WizardStyle=modern dynamic includetitlebar hidebevels
WizardBackColor=#E7E5E1
WizardBackColorDynamicDark=#0E0D0C
WizardImageFile=art\wizard-light.png
WizardImageFileDynamicDark=art\wizard-dark.png
WizardImageBackColor=#FFFFFF
WizardImageBackColorDynamicDark=#131211
WizardSmallImageFile=art\small-light.png
WizardSmallImageFileDynamicDark=art\small-dark.png
WizardSmallImageBackColor=#E7E5E1
WizardSmallImageBackColorDynamicDark=#0E0D0C

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel1=Install Enkefalos IQ
WelcomeLabel2=Chat and code with language models, and make models smaller. Everything runs on this computer.%n%nClose other programs before you continue.
FinishedHeadingLabel=Enkefalos IQ is installed
FinishedLabelNoIcons=Enkefalos IQ is ready.
FinishedLabel=Enkefalos IQ is ready. Open it from the Start menu.
ClickFinish=Click Finish to close Setup.

[Tasks]
Name: "desktopicon"; Description: "Add a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "Enkefalos.IQ"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "Enkefalos.IQ"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open Enkefalos IQ"; Flags: nowait postinstall skipifsilent
; an update from inside the app: open the new version when it asked for that (Restart now)
; runasoriginaluser: after an install for all users, the app must not run with administrator rights
Filename: "{app}\{#AppExe}"; Flags: nowait runasoriginaluser; Check: Relaunch

[Code]
// The app starts this installer with /update=1 and then closes. While it runs, it holds the mutex
// EnkefalosIQ.Running: wait for it to end (up to 2 minutes) before replacing its files.
function InitializeSetup(): Boolean;
var
  Tries: Integer;
begin
  if ExpandConstant('{param:update|0}') = '1' then
  begin
    Tries := 0;
    while CheckForMutexes('EnkefalosIQ.Running') and (Tries < 240) do
    begin
      Sleep(500);
      Tries := Tries + 1;
    end;
  end;
  Result := True;
end;

function Relaunch(): Boolean;
begin
  Result := ExpandConstant('{param:relaunch|0}') = '1';
end;

