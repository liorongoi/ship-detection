; Installs for the current user only, without administrator rights (SEC-6).
[Setup]
AppId={{6B0C6A53-2E0B-4B6F-9C5C-0E5C1E6A7D11}
AppName=VISINT Baseline
AppVersion={#Version}
AppPublisher=VISINT Baseline
; An update stays in the folder of the version before it, which was named Target Finder up to 0.9.
DefaultDirName={localappdata}\Programs\VISINT Baseline
DisableProgramGroupPage=yes
; Always in the user's own profile, where other users cannot change the program.
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=visint-baseline-{#Version}-{#Kind}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\app.ico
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
Source: "{#App}\*"; Excludes: "\models\*,\chat\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
#if Kind == "nvidia"
Source: "{#App}\chat\*"; DestDir: "{app}\chat"; Tasks: chat; Flags: ignoreversion recursesubdirs
; The language model is two large files that seldom change. They lie beside the installer, so that
; an update does not carry them again.
Source: "{src}\{#ChatModel1}"; DestDir: "{app}\chat"; Tasks: chat; Flags: external ignoreversion skipifsourcedoesntexist
Source: "{src}\{#ChatModel2}"; DestDir: "{app}\chat"; Tasks: chat; Flags: external ignoreversion skipifsourcedoesntexist
#endif

; Only for Setup itself, see PrepareToInstall
Source: "close.py"; Flags: dontcopy

[InstallDelete]
; Files that an older version had and this one does not must not stay behind.
; The icons of the versions that were named Target Finder
Type: files; Name: "{autoprograms}\Target Finder.lnk"
Type: files; Name: "{autoprograms}\Target Finder guide.lnk"
Type: files; Name: "{autodesktop}\Target Finder.lnk"
Type: files; Name: "{app}\target-finder.ico"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\chat\llama"
#if Kind == "nvidia"
Type: filesandordirs; Name: "{app}\chat"; Tasks: not chat
; The language model of version 0.7.0
Type: files; Name: "{app}\chat\gemma-4-12b-it-qat-q4_0.gguf"
#else
Type: filesandordirs; Name: "{app}\chat"
#endif

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"

[Tasks]
Name: "airgapped"; Description: "This computer must never use the internet: leave out all internet functions"; Flags: unchecked
#if Kind == "nvidia"
Name: "chat"; Description: "Install the chat assistant, which answers questions about your targets and images (26 GB more)"; Flags: unchecked
#endif

[Icons]
Name: "{autoprograms}\VISINT Baseline"; Filename: "{app}\python\pythonw.exe"; Parameters: "{code:Start}"; WorkingDir: "{app}"; IconFilename: "{app}\app.ico"
Name: "{autoprograms}\VISINT Baseline guide"; Filename: "{app}\guide\index.html"
Name: "{autodesktop}\VISINT Baseline"; Filename: "{app}\python\pythonw.exe"; Parameters: "{code:Start}"; WorkingDir: "{app}"; IconFilename: "{app}\app.ico"

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "{code:Start}"; WorkingDir: "{app}"; Description: "Open VISINT Baseline"; Flags: postinstall nowait skipifsilent

[Messages]
; The library with the operator's images and shapefiles is outside this folder (INS-6).
ConfirmUninstall=Remove %1 from this computer?%n%nYour library with images, reviews and shapefiles stays.

[Code]
function Start(Param: String): String;
begin
  Result := ExpandConstant('-I -m visint_service.main --models "{app}\models" --area "{app}\area"');
  if WizardIsTaskSelected('airgapped') then
    Result := Result + ' --air-gapped';
#if Kind == "nvidia"
  if WizardIsTaskSelected('chat') then
    Result := Result + ExpandConstant(' --chat "{app}\chat"');
#endif
end;

// Runs close.py with the version that is there. False if there is none, or its Python does not start.
function AskOldVersion(What: String; var Answer: Integer): Boolean;
var
  Python: String;
begin
  Python := ExpandConstant('{app}\python\python.exe');
  Result := FileExists(Python)
    and Exec(Python, '-I "' + ExpandConstant('{tmp}\close.py') + '" "' + ExpandConstant('{app}') + '" ' + What,
      ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, Answer);
end;

// Windows cannot close the app, because it has no window. This comes before Setup looks for open files.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Answer: Integer;
begin
  Result := '';
  ExtractTemporaryFile('close.py');
  if not AskOldVersion('look', Answer) or (Answer <> 3) then
    exit;
  if SuppressibleMsgBox('The app is open, also if you closed its page in the browser. Setup closes it now.' + #13#10#13#10
    + 'A running search for targets is paused and keeps its progress. A training that runs is lost.',
    mbConfirmation, MB_OKCANCEL, IDOK) <> IDOK then
    Result := 'Nothing was changed. Run Setup again when the app may be closed.'
  else if not AskOldVersion('close', Answer) or (Answer <> 0) then
    Result := 'The app could not be closed. Restart the computer and run Setup again.';
end;

#if Kind == "nvidia"
function ModelMissing(Name: String): Boolean;
begin
  Result := not FileExists(ExpandConstant('{src}\') + Name)
    and not FileExists(ExpandConstant('{app}\chat\') + Name);
end;

function NextButtonClick(Page: Integer): Boolean;
var
  FreeBytes, AllBytes: Int64;
begin
  Result := True;
  if (Page = wpSelectTasks) and WizardIsTaskSelected('chat')
    and (ModelMissing('{#ChatModel1}') or ModelMissing('{#ChatModel2}')) then
  begin
    SuppressibleMsgBox('The chat assistant needs its language model. Put the files' + #13#10
      + '{#ChatModel1}' + #13#10
      + '{#ChatModel2}' + #13#10
      + 'in the folder of this installer and press Next again, or go on without the assistant.',
      mbError, MB_OK, IDOK);
    Result := False;
  end
  // Setup does not count files that lie beside it. The app needs about 10 GB besides these.
  else if (Page = wpSelectTasks) and WizardIsTaskSelected('chat')
    and not FileExists(ExpandConstant('{app}\chat\{#ChatModel1}'))
    and GetSpaceOnDisk64(ExtractFileDrive(ExpandConstant('{app}')), FreeBytes, AllBytes)
    and (FreeBytes div 1000000000 < 36) then
  begin
    SuppressibleMsgBox('The app and the chat assistant need 36 GB of free space on the disk with' + #13#10
      + 'your user folder. Make room and press Next again, or go on without the assistant.',
      mbError, MB_OK, IDOK);
    Result := False;
  end;
end;
#endif
