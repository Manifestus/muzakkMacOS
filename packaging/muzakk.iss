; Inno Setup script for Muzakk Player. Build with packaging\build_windows.ps1.
#define AppName "Muzakk Player"
#ifndef AppVersion
  #define AppVersion "3.7"
#endif
#ifndef DistDir
  #define DistDir "..\build\dist"
#endif
#ifndef OutDir
  #define OutDir "..\build\installer"
#endif
#define AppExe "Muzakk Player.exe"
; Never change this id: it is how Setup recognises an installed Muzakk Player and
; updates it in place instead of installing a second copy (2.9b and later).
#define AppGuid "8F3C2A71-5B9E-4D2A-9C1F-6E4B7A2D9C31"

[Setup]
AppId={{{#AppGuid}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Muzakk
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
; Updating: reuse the installed version's folder, Start menu group, options and
; install mode (all users / this user), and only ask "where to install" the first time.
UsePreviousAppDir=yes
UsePreviousGroup=yes
UsePreviousTasks=yes
UsePreviousPrivileges=yes
DisableDirPage=auto
DisableWelcomePage=no
DisableProgramGroupPage=yes
; Program Files needs admin; the dialog also offers a per-user install
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutDir}
OutputBaseFilename=Muzakk-Player-{#AppVersion}-Setup
SetupIconFile=..\assets\muzakk.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#DistDir}\Muzakk Player\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; an update must not keep program files of the version it replaces
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
function InstalledVersion(): String;
var
  Key: String;
begin
  Key := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{' + '{#AppGuid}' + '}_is1';
  if not RegQueryStringValue(HKLM, Key, 'DisplayVersion', Result) then
    if not RegQueryStringValue(HKCU, Key, 'DisplayVersion', Result) then
      Result := '';
end;

procedure InitializeWizard();
var
  Old: String;
begin
  Old := InstalledVersion();
  if Old <> '' then
    WizardForm.WelcomeLabel2.Caption :=
      '{#AppName} ' + Old + ' is installed on this computer.' + #13#10 + #13#10 +
      'Setup will update it to version {#AppVersion} in the same folder. ' +
      'Your library, playlists and settings are kept.' + #13#10 + #13#10 +
      'Click Next to continue.';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{userappdata}\{#AppName}');
    if DirExists(DataDir) then
      if SuppressibleMsgBox('Also delete your Muzakk Player music library list and settings?' + #13#10 +
                            '(Your music files are never touched.)',
                            mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
