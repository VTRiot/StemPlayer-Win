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
english.TaskFetchFfmpeg=Install ffmpeg now, needed to read songs (connects to the Internet with winget; about 115 MB; distributed under GPL-3.0)
english.FetchingFfmpeg=Installing ffmpeg with winget (about 115 MB). This can take a few minutes...
english.FetchFfmpegFailed=ffmpeg could not be installed. StemPlayer is installed, but it cannot read songs without ffmpeg.%n%nInstall it by hand in PowerShell:%n  winget install Gyan.FFmpeg.Essentials%n(If winget is not available, see Step 2 in the README.)%n%nDetails: %1
english.FetchFailed=The model data could not be downloaded. StemPlayer is installed, but it cannot separate songs until the data is fetched.%n%nRun this once in PowerShell, in the install folder:%n  .\StemPlayer.exe --stemcore-child fetch-model | Write-Output%n%nDetails: %1
english.NoFfmpeg=ffmpeg was not found. StemPlayer needs it to read songs. Install it (for example: winget install Gyan.FFmpeg.Essentials), then start StemPlayer again. See Step 2 in the README.
english.UninstallKeeps=StemPlayer was removed. Your separated songs and logs, the song lists saved in the default location, the remembered volume and position, and your settings (all under %1), and the downloaded model data were kept. If ffmpeg is installed, it was left as it is. Delete them yourself if you no longer need them. Deleting that folder also deletes the saved song lists, the remembered volume and position, and the settings.
english.FolderPageTitle=Default folders
english.FolderPageDesc=Where should StemPlayer start when it asks you for a song or a place to save?
english.FolderPageSub=Choose the folder that holds your songs and the folder you want exported files to start in. You can change them later in StemPlayer (the gear button).
english.MusicDirPrompt=Songs folder:
english.ExportDirPrompt=Export folder:
english.SettingsWriteFailed=The default folders could not be saved to %1. StemPlayer is installed and will start in its usual folders.
japanese.TaskFetchModel=分離に使うモデルのデータを、いま取る（外へ接続します。約 84 MB）
japanese.TaskGroupSetup=設定:
japanese.FetchingModel=分離に使うモデルのデータを取っています（約 84 MB）。数分かかることがあります...
japanese.TaskFetchFfmpeg=曲を読むのに要る ffmpeg を、いま入れる（winget で外へ接続して取ります。約 115 MB。配布元の条件 GPL-3.0 に従う物です）
japanese.FetchingFfmpeg=winget で ffmpeg を入れています（約 115 MB）。数分かかることがあります...
japanese.FetchFfmpegFailed=ffmpeg を入れられませんでした。StemPlayer は入りましたが、ffmpeg が無いと曲を読めません。%n%nPowerShell から次を打って、手で入れてください。%n  winget install Gyan.FFmpeg.Essentials%n（winget が使えないときは、README の手順 2 を見てください。）%n%n記録: %1
japanese.FetchFailed=モデルのデータを取れませんでした。StemPlayer は入りましたが、データを取るまでは曲を分けられません。%n%nインストール先のフォルダで、PowerShell から次を 1 回打ってください。%n  .\StemPlayer.exe --stemcore-child fetch-model | Write-Output%n%n詳細: %1
japanese.NoFfmpeg=ffmpeg が見つかりません。StemPlayer が曲を読むのに要ります。入れてから（例: winget install Gyan.FFmpeg.Essentials）、StemPlayer を開き直してください。README の手順 2 を見てください。
japanese.UninstallKeeps=StemPlayer を消しました。分けた曲と記録、既定の置き場に保存した曲の一覧、音量と位置の覚え、設定（どれも %1 の下）と、取ったモデルのデータは残してあります。ffmpeg が入っている場合は、そのまま残ります。要らなければ、自分で消してください。そのフォルダを消すと、保存した曲の一覧・音量と位置の覚え・設定も消えます。
japanese.FolderPageTitle=既定のフォルダ
japanese.FolderPageDesc=曲を選ぶ窓と、書き出しの保存の窓は、どのフォルダから始めますか。
japanese.FolderPageSub=曲を置いているフォルダと、書き出したファイルを置きたいフォルダを選んでください。あとで変えたいときは、StemPlayer の歯車のボタンから変えられます。
japanese.MusicDirPrompt=曲のフォルダ:
japanese.ExportDirPrompt=書き出し先のフォルダ:
japanese.SettingsWriteFailed=既定のフォルダを %1 に保存できませんでした。StemPlayer は入りました。いつもの場所から始まります。

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "fetchmodel"; Description: "{cm:TaskFetchModel}"; GroupDescription: "{cm:TaskGroupSetup}"
Name: "fetchffmpeg"; Description: "{cm:TaskFetchFfmpeg}"; GroupDescription: "{cm:TaskGroupSetup}"; Check: not FfmpegFound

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
  // 画面に出したはじめの値と、settings.json に在った値（触っていない欄は、在った値をそのまま残す）
  ShownDirs, KeptDirs: array[0..1] of String;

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

function ExpandEnvironmentStringsW(lpSrc: String; lpDst: String; nSize: DWORD): DWORD;
  external 'ExpandEnvironmentStringsW@kernel32.dll stdcall';

{ The full path of Name in the first folder of a PATH-style list that has it, or ''. A quoted folder may hold a
  semicolon. Only absolute folders count, so that the current folder is never searched. }
function FindInPaths(const Paths, Name: String): String;
var
  I: Integer;
  C: Char;
  Dir: String;
  Quoted: Boolean;
begin
  Result := '';
  Dir := '';
  Quoted := False;
  for I := 1 to Length(Paths) + 1 do
  begin
    if I > Length(Paths) then
      C := #0
    else
      C := Paths[I];
    if C = '"' then
      Quoted := not Quoted
    else if (C = #0) or ((C = ';') and not Quoted) then
    begin
      Dir := Trim(Dir);
      if (Copy(Dir, 2, 1) = ':') or (Copy(Dir, 1, 2) = '\\') then
        if FileExists(AddBackslash(Dir) + Name) then
        begin
          Result := AddBackslash(Dir) + Name;
          Exit;
        end;
      Dir := '';
    end
    else
      Dir := Dir + C;
  end;
end;

{ The Path value kept in the registry, with %...% expanded. It already holds what an installer added after
  this process started. Setup is a 32-bit process, so %ProgramFiles% is replaced first. }
function RegistryPath(const RootKey: Integer; const SubKey: String): String;
var
  Raw, Buf: String;
  Size: DWORD;
begin
  Result := '';
  if not RegQueryStringValue(RootKey, SubKey, 'Path', Raw) then
    Exit;
  Result := Raw;
  if IsWin64 then
    StringChangeEx(Raw, '%ProgramFiles%', ExpandConstant('{commonpf64}'), True);
  Size := ExpandEnvironmentStringsW(Raw, '', 0);
  if Size = 0 then
    Exit;
  SetLength(Buf, Size);
  if ExpandEnvironmentStringsW(Raw, Buf, Size) = Size then
    Result := Copy(Buf, 1, Size - 1);
end;

{ Only decides whether to offer the task. StemPlayer.exe itself judges whether ffmpeg is usable. }
function FfmpegFound: Boolean;
begin
  Result := (FindInPaths(GetEnv('PATH'), 'ffmpeg.exe') <> '')
    or (FindInPaths(RegistryPath(HKCU, 'Environment'), 'ffmpeg.exe') <> '')
    or (FindInPaths(RegistryPath(HKLM, 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'), 'ffmpeg.exe') <> '')
    or FileExists(ExpandConstant('{localappdata}\Microsoft\WinGet\Links') + '\ffmpeg.exe');
end;

function MultiByteToWideChar(CodePage, dwFlags: DWORD; lpMultiByteStr: AnsiString; cbMultiByte: Integer;
  lpWideCharStr: String; cchWideChar: Integer): Integer;
  external 'MultiByteToWideChar@kernel32.dll stdcall';

// Chr は 255 を超える字を切り詰めるので、\uXXXX の 1 字は値をそのまま置いて作る。
procedure MoveMemory(Dest: String; var Source: Word; Count: DWORD);
  external 'RtlMoveMemory@kernel32.dll stdcall';

function CodeUnit(Code: Word): Char;
var
  Buf: String;
begin
  SetLength(Buf, 1);
  MoveMemory(Buf, Code, 2);
  Result := Buf[1];
end;

// 日本語のパスを化けさせないため UTF-8 として読む。読めない・UTF-8 でないファイルは空（＝無い扱い）。
function ReadUtf8File(const FileName: String): String;
var
  Raw: AnsiString;
  Size: Integer;
begin
  Result := '';
  if not LoadStringFromFile(FileName, Raw) then
    Exit;
  if Length(Raw) = 0 then
    Exit;
  // 65001 = UTF-8、8 = 壊れたバイトは失敗にする
  Size := MultiByteToWideChar(65001, 8, Raw, Length(Raw), '', 0);
  if Size <= 0 then
    Exit;
  SetLength(Result, Size);
  if MultiByteToWideChar(65001, 8, Raw, Length(Raw), Result, Size) <> Size then
    Result := '';
end;

// I の位置の " から JSON の文字列を 1 つ読み、I を閉じの " の次へ進める。形がおかしければ False。
function ReadJsonString(const S: String; var I: Integer; var Value: String): Boolean;
var
  C: Char;
  Hex: String;
  J: Integer;
begin
  Result := False;
  Value := '';
  I := I + 1;
  while I <= Length(S) do
  begin
    C := S[I];
    I := I + 1;
    if C = '"' then
    begin
      Result := True;
      Exit;
    end;
    if C = '\' then
    begin
      if I > Length(S) then
        Exit;
      C := S[I];
      I := I + 1;
      case C of
        '"', '\', '/': ;
        'b': C := #8;
        'f': C := #12;
        'n': C := #10;
        'r': C := #13;
        't': C := #9;
        'u':
          begin
            Hex := Copy(S, I, 4);
            if Length(Hex) <> 4 then
              Exit;
            for J := 1 to 4 do
              if Pos(Copy(Hex, J, 1), '0123456789abcdefABCDEF') = 0 then
                Exit;
            C := CodeUnit(StrToIntDef('$' + Hex, 0));
            I := I + 4;
          end;
      else
        Exit;
      end;
    end;
    Value := Value + C;
  end;
end;

// いちばん外側の項目 Key の文字列の値。値の中の同じ字に釣られないよう、文字列を丸ごと読み飛ばしながら探す。
// 無い・文字列でない・形がおかしいときは ''。
function JsonStringValue(const Json, Key: String): String;
var
  I, Depth: Integer;
  Text, Name, Value: String;
  C: Char;
  J: Integer;
begin
  Result := '';
  Text := Trim(Json);
  if Copy(Text, 1, 1) = #$FEFF then
  begin
    Text := Copy(Text, 2, Length(Text));
    Text := Trim(Text);
  end;
  if (Copy(Text, 1, 1) <> '{') or (Copy(Text, Length(Text), 1) <> '}') then
    Exit;
  Depth := 0;
  I := 1;
  while I <= Length(Text) do
  begin
    C := Text[I];
    if C = '"' then
    begin
      if not ReadJsonString(Text, I, Name) then
      begin
        Result := '';
        Exit;
      end;
      if (Depth = 1) and (Name = Key) and (Copy(Trim(Copy(Text, I, Length(Text))), 1, 1) = ':') then
      begin
        while Copy(Text, I, 1) <> ':' do
          I := I + 1;
        // Trim(Copy(...)) と重ねて書くと、途中で ANSI を通り、その機械の文字コードに無い字が ? になる
        Value := Copy(Text, I + 1, Length(Text));
        Value := Trim(Value);
        I := I + 1;
        // 同じ項目が 2 つあれば、アプリの読み方と同じく後の方
        Result := '';
        if Copy(Value, 1, 1) = '"' then
        begin
          J := 1;
          if ReadJsonString(Value, J, Name) then
            Result := Name;
        end;
      end;
    end
    else
    begin
      if (C = '{') or (C = '[') then
        Depth := Depth + 1
      else if (C = '}') or (C = ']') then
        Depth := Depth - 1;
      I := I + 1;
    end;
  end;
end;

// settings.json の今の値（絶対パス）。無い・使えない形のときは ''。フォルダが今在るかは見ない。
function SavedDir(const Key: String): String;
var
  Dir: String;
begin
  Result := '';
  try
    Dir := JsonStringValue(ReadUtf8File(SettingsFile), Key);
    StringChangeEx(Dir, '/', '\', True);
    if (Copy(Dir, 2, 2) = ':\') or (Copy(Dir, 1, 2) = '\\') then
      Result := CleanDir(Dir);
  except
    // 読み取りの失敗でセットアップを止めない
    Result := '';
  end;
end;

// 欄のはじめの値。アプリの中で変えた値が、次の版を入れた時に前のフォルダへ戻らないように、settings.json の値を先にする。
// そのフォルダが今は無いとき（外付けのドライブなど）は、画面には Fallback を出し、触られなければ書く時に元の値を残す。
procedure FillDir(const Index: Integer; const Key, Fallback: String);
begin
  KeptDirs[Index] := SavedDir(Key);
  if (KeptDirs[Index] <> '') and DirExists(KeptDirs[Index]) then
    FolderPage.Values[Index] := KeptDirs[Index]
  else
    FolderPage.Values[Index] := Fallback;
  ShownDirs[Index] := CleanDir(FolderPage.Values[Index]);
end;

function ChosenDir(const Index: Integer; const Key: String): String;
begin
  Result := CleanDir(FolderPage.Values[Index]);
  if Result <> ShownDirs[Index] then
    Exit;
  // 画面を出した後にアプリの中で変えていれば、そちらを残す（書く直前に読み直す）
  if SavedDir(Key) <> '' then
    Result := SavedDir(Key)
  else if KeptDirs[Index] <> '' then
    Result := KeptDirs[Index];
end;

procedure InitializeWizard;
begin
  FolderPage := CreateInputDirPage(wpSelectDir, CustomMessage('FolderPageTitle'), CustomMessage('FolderPageDesc'),
    CustomMessage('FolderPageSub'), False, '');
  FolderPage.Add(CustomMessage('MusicDirPrompt'));
  FolderPage.Add(CustomMessage('ExportDirPrompt'));
  // 今の settings.json の値。無ければ前に入れた時の値（Setup が Unicode のまま覚えている）、それも無ければミュージック
  FillDir(0, 'music_dir', GetPreviousData('MusicDir', DefaultMusicDir));
  FillDir(1, 'export_dir', GetPreviousData('ExportDir', DefaultMusicDir));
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
  Lines[0] := '{"music_dir": "' + JsonEscape(ChosenDir(0, 'music_dir')) + '", "export_dir": "' + JsonEscape(ChosenDir(1, 'export_dir')) + '"}';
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

{ StemPlayer.exe installs with winget, stops it when it takes too long, and judges by looking for ffmpeg
  the same way the app does. }
procedure FetchFfmpeg;
var
  Log: String;
  Rc: Integer;
begin
  Log := DataRoot + '\fetch_ffmpeg.log';
  WizardForm.StatusLabel.Caption := CustomMessage('FetchingFfmpeg');
  WizardForm.FilenameLabel.Caption := '';
  if (not Exec(ExpandConstant('{app}\StemPlayer.exe'), '--setup-ffmpeg', ExpandConstant('{app}'), SW_HIDE,
    ewWaitUntilTerminated, Rc)) or (Rc <> 0) then
    SuppressibleMsgBox(FmtMessage(CustomMessage('FetchFfmpegFailed'), [Log]), mbError, MB_OK, IDOK);
end;

function FfmpegUsable: Boolean;
var
  Started: Boolean;
  Rc: Integer;
begin
  Started := Exec(ExpandConstant('{app}\StemPlayer.exe'), '--check-ffmpeg', ExpandConstant('{app}'), SW_HIDE,
    ewWaitUntilTerminated, Rc);
  Result := Started and (Rc = 0);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WriteSettings;
    if WizardIsTaskSelected('fetchmodel') then
      FetchModel;
    if WizardIsTaskSelected('fetchffmpeg') then
      FetchFfmpeg;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    if not FfmpegUsable then
      WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + CustomMessage('NoFfmpeg');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usDone then
    SuppressibleMsgBox(FmtMessage(CustomMessage('UninstallKeeps'), [DataRoot]), mbInformation, MB_OK, IDOK);
end;
