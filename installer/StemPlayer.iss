; StemPlayer installer script (Inno Setup 6).
; Build:  ISCC.exe /DAppVersion=<version> [/DAppPublisher=<name>] [/DLicenseFile=<path>] StemPlayer.iss
; Version: must match [window] version in config\default.toml (pass it with /DAppVersion).
; 日本語: 版は config\default.toml の [window] version と同じ値を /DAppVersion で渡す。

; No default: a build without /DAppVersion stops, so that an old number is never shipped.
#ifndef AppVersion
  #error AppVersion is not set. Pass /DAppVersion=<version> (the [window] version in config\default.toml).
#endif
#ifndef AppPublisher
  #define AppPublisher "VTRiot"
#endif
#define AppName "StemPlayer"
#define AppExe "StemPlayer.exe"

[Setup]
AppId={{8F3C6B52-4D1E-4A7B-9C0A-5E2D7B1F3A64}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\StemPlayer
DefaultGroupName=StemPlayer
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\app\assets\StemPlayer.ico
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=Output
OutputBaseFilename=StemPlayer-Setup-{#AppVersion}
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
#ifdef LicenseFile
LicenseFile={#LicenseFile}
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[CustomMessages]
english.TaskFetchModel=Download the separation model data now (connects to the Internet; about 84 MB)
english.TaskGroupSetup=Setup:
english.FetchingModel=Downloading the separation model data (about 84 MB). This can take a few minutes...
english.FetchFailed=The model data could not be downloaded. StemPlayer is installed, but it cannot separate songs until the data is fetched.%n%nRun this once in PowerShell, in the install folder:%n  .\StemPlayer.exe --stemcore-child fetch-model | Write-Output%n%nDetails: %1
english.NoFfmpeg=ffmpeg was not found on PATH. StemPlayer needs it to read songs. Install it (for example: winget install Gyan.FFmpeg) and open a new window. See Step 2 in the README.
english.UninstallKeeps=StemPlayer was removed. Your separated songs and logs, the song lists saved in the default location, the remembered volume and position, and your settings (all under %1), and the downloaded model data were kept. Delete them yourself if you no longer need them. Deleting that folder also deletes the saved song lists, the remembered volume and position, and the settings.
english.FolderPageTitle=Default folders
english.FolderPageDesc=Where should StemPlayer start when it asks you for a song or a place to save?
english.FolderPageSub=Choose the folder that holds your songs and the folder you want exported files to start in. You can run this installer again later to change them.
english.MusicDirPrompt=Songs folder:
english.ExportDirPrompt=Export folder:
english.SettingsWriteFailed=The default folders could not be saved to %1. StemPlayer is installed and will start in its usual folders.
japanese.TaskFetchModel=分離に使うモデルのデータを、いま取る（外へ接続します。約 84 MB）
japanese.TaskGroupSetup=設定:
japanese.FetchingModel=分離に使うモデルのデータを取っています（約 84 MB）。数分かかることがあります...
japanese.FetchFailed=モデルのデータを取れませんでした。StemPlayer は入りましたが、データを取るまでは曲を分けられません。%n%nインストール先のフォルダで、PowerShell から次を 1 回打ってください。%n  .\StemPlayer.exe --stemcore-child fetch-model | Write-Output%n%n詳細: %1
japanese.NoFfmpeg=ffmpeg が PATH に見つかりません。StemPlayer が曲を読むのに要ります。入れてから（例: winget install Gyan.FFmpeg）、新しい窓を開いてください。README の手順 2 を見てください。
japanese.UninstallKeeps=StemPlayer を消しました。分けた曲と記録、既定の置き場に保存した曲の一覧、音量と位置の覚え、設定（どれも %1 の下）と、取ったモデルのデータは残してあります。要らなければ、自分で消してください。そのフォルダを消すと、保存した曲の一覧・音量と位置の覚え・設定も消えます。
japanese.FolderPageTitle=既定のフォルダ
japanese.FolderPageDesc=曲を選ぶ窓と、書き出しの保存の窓は、どのフォルダから始めますか。
japanese.FolderPageSub=曲を置いているフォルダと、書き出したファイルを置きたいフォルダを選んでください。あとで変えたいときは、このインストーラーをもう一度実行してください。
japanese.MusicDirPrompt=曲のフォルダ:
japanese.ExportDirPrompt=書き出し先のフォルダ:
japanese.SettingsWriteFailed=既定のフォルダを %1 に保存できませんでした。StemPlayer は入りました。いつもの場所から始まります。

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "fetchmodel"; Description: "{cm:TaskFetchModel}"; GroupDescription: "{cm:TaskGroupSetup}"

[Files]
Source: "..\dist\StemPlayer\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion
; Development backups (*.bak*) that sit next to a license text are not installed.
; setuptools is not part of the built app (tools\build_exe.py excludes it), so its license folder is not installed.
Source: "..\licenses\*"; DestDir: "{app}\licenses"; Excludes: "*.bak*,\setuptools"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.en.md"; DestDir: "{app}"; Flags: ignoreversion
; The READMEs show these images by relative paths under docs/.
Source: "..\docs\banner.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\screen_*.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\docs\num_*.png"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\StemPlayer"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\StemPlayer"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; Launch through the shell (explorer.exe), not as a child of the installer. A first launch as the installer's
; child failed to start ffmpeg and then crashed the window; a launch from the Start menu did not.
Filename: "{win}\explorer.exe"; Parameters: """{app}\{#AppExe}"""; Description: "{cm:LaunchProgram,StemPlayer}"; Flags: nowait postinstall skipifsilent

[Code]
var
  FolderPage: TInputDirWizardPage;

function DataRoot: String;
begin
  Result := ExpandConstant('{localappdata}\StemPlayer');
end;

function SettingsFile: String;
begin
  Result := DataRoot + '\settings.json';
end;

{ The user's Music folder (the profile folder when there is none). }
function DefaultMusicDir: String;
var
  Profile: String;
begin
  Profile := ExpandConstant('{%USERPROFILE}');
  if Profile = '' then
    Profile := ExpandConstant('{userdocs}');
  Result := Profile + '\Music';
  if not DirExists(Result) then
    Result := Profile;
end;

{ Escape a string for a JSON string value: backslash and double quote. }
function JsonEscape(const S: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 1 to Length(S) do
  begin
    if S[I] = '\' then
      Result := Result + '\\'
    else if S[I] = '"' then
      Result := Result + '\"'
    else
      Result := Result + S[I];
  end;
end;

function CleanDir(const S: String): String;
begin
  Result := Trim(S);
  if Result <> '' then
    Result := RemoveBackslashUnlessRoot(Result);
end;

procedure InitializeWizard;
begin
  FolderPage := CreateInputDirPage(wpSelectDir, CustomMessage('FolderPageTitle'), CustomMessage('FolderPageDesc'),
    CustomMessage('FolderPageSub'), False, '');
  FolderPage.Add(CustomMessage('MusicDirPrompt'));
  FolderPage.Add(CustomMessage('ExportDirPrompt'));
  { the choice of the previous install (kept by Setup, Unicode safe); otherwise the Music folder }
  FolderPage.Values[0] := GetPreviousData('MusicDir', DefaultMusicDir);
  FolderPage.Values[1] := GetPreviousData('ExportDir', DefaultMusicDir);
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'MusicDir', FolderPage.Values[0]);
  SetPreviousData(PreviousDataKey, 'ExportDir', FolderPage.Values[1]);
end;

// Write settings.json (music_dir and export_dir) as UTF-8 without a BOM.
// A silent install keeps a settings.json that is already there.
procedure WriteSettings;
var
  Lines: TArrayOfString;
begin
  if WizardSilent and FileExists(SettingsFile) then
    Exit;
  ForceDirectories(DataRoot);
  SetArrayLength(Lines, 1);
  Lines[0] := '{"music_dir": "' + JsonEscape(CleanDir(FolderPage.Values[0])) + '", "export_dir": "' + JsonEscape(CleanDir(FolderPage.Values[1])) + '"}';
  if not SaveStringsToUTF8FileWithoutBOM(SettingsFile, Lines, False) then
    SuppressibleMsgBox(FmtMessage(CustomMessage('SettingsWriteFailed'), [SettingsFile]), mbError, MB_OK, IDOK);
end;

procedure FetchModel;
var
  Log, Params: String;
  Rc: Integer;
begin
  ForceDirectories(DataRoot);
  Log := DataRoot + '\fetch_model.log';
  { cmd.exe gives the windowed exe a real stdout (a file), which the fetch command needs }
  Params := '/c ""' + ExpandConstant('{app}\{#AppExe}') + '" --stemcore-child fetch-model > "' + Log + '" 2>&1"';
  WizardForm.StatusLabel.Caption := CustomMessage('FetchingModel');
  WizardForm.FilenameLabel.Caption := '';
  if (not Exec(ExpandConstant('{cmd}'), Params, '', SW_HIDE, ewWaitUntilTerminated, Rc)) or (Rc <> 0) then
  begin
    SuppressibleMsgBox(FmtMessage(CustomMessage('FetchFailed'), [Log]), mbError, MB_OK, IDOK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WriteSettings;
    if WizardIsTaskSelected('fetchmodel') then
      FetchModel;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    if FileSearch('ffmpeg.exe', GetEnv('PATH')) = '' then
      WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + CustomMessage('NoFfmpeg');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usDone then
    SuppressibleMsgBox(FmtMessage(CustomMessage('UninstallKeeps'), [DataRoot]), mbInformation, MB_OK, IDOK);
end;
