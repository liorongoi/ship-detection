; Installs for the current user only, without administrator rights (SEC-6).
[Setup]
AppId={{6B0C6A53-2E0B-4B6F-9C5C-0E5C1E6A7D11}
AppName=Ship Finder
AppVersion={#Version}
AppPublisher=Ship Finder
DefaultDirName={localappdata}\Programs\Ship Finder
DisableProgramGroupPage=yes
; Always in the user's own profile, where other users cannot change the program.
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=ship-finder-{#Version}-{#Kind}
SetupIconFile=ship-finder.ico
UninstallDisplayIcon={app}\ship-finder.ico
Compression=lzma2/fast
SolidCompression=no
; One file may not be larger than 2.1 GB, so the rest goes in .bin files beside it.
DiskSpanning=yes
DiskSliceSize=2000000000
WizardStyle=modern
CloseApplications=yes

[Files]
; The model files do not get smaller by packing them.
Source: "{#App}\models\*"; DestDir: "{app}\models"; Flags: ignoreversion nocompression
Source: "{#App}\*"; Excludes: "\models\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[InstallDelete]
; Files that an older version had and this one does not must not stay behind.
Type: filesandordirs; Name: "{app}\python"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"

[Tasks]
Name: "airgapped"; Description: "This computer must never use the internet: leave out all internet functions"; Flags: unchecked

[Icons]
Name: "{autoprograms}\Ship Finder"; Filename: "{app}\python\pythonw.exe"; Parameters: "{code:Start}"; WorkingDir: "{app}"; IconFilename: "{app}\ship-finder.ico"
Name: "{autoprograms}\Ship Finder guide"; Filename: "{app}\guide\index.html"
Name: "{autodesktop}\Ship Finder"; Filename: "{app}\python\pythonw.exe"; Parameters: "{code:Start}"; WorkingDir: "{app}"; IconFilename: "{app}\ship-finder.ico"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "{code:Start}"; WorkingDir: "{app}"; Description: "Open Ship Finder"; Flags: postinstall nowait skipifsilent

[Messages]
; The library with the operator's images and shapefiles is outside this folder (INS-6).
ConfirmUninstall=Remove %1 from this computer?%n%nYour library with images, reviews and shapefiles stays.

[Code]
function Start(Param: String): String;
begin
  Result := ExpandConstant('-I -m shipdet_service.main --models "{app}\models" --area "{app}\area"');
  if WizardIsTaskSelected('airgapped') then
    Result := Result + ' --air-gapped';
end;
