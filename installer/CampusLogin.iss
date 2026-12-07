; CampusLogin 安装包脚本, 用 Inno Setup 6 编译:
;   "E:\Inno Setup 6\ISCC.exe" installer\CampusLogin.iss
; 先用 PyInstaller 按 CampusLogin.spec 打出 dist\CampusLogin.exe, 再跑本脚本。
; 版本号可在命令行覆盖: ISCC /DAppVersion=1.1.0 installer\CampusLogin.iss
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "DGUT 校园网助手"
#define AppExe "CampusLogin.exe"
#define AppUrl "https://github.com/wghsx/CampusLogin"
; 一块非系统盘都没有时 (单硬盘只分了 C 区), 退到用户目录, 不需要管理员权限
#define FallbackDir "{localappdata}\Programs\CampusLogin"

[Setup]
AppId={{8D835AFC-28DC-4A11-B876-03EA448951F3}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=wghsx
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}
VersionInfoVersion={#AppVersion}
ArchitecturesAllowed=x64compatible
DefaultGroupName={#AppName}
DefaultDirName={code:GetDefaultDir}
DisableDirPage=no
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=CampusLogin-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
RestartApplications=no

[Languages]
Name: "zh"; MessagesFile: "ChineseSimplified.isl"

[Messages]
WelcomeLabel2=现在将安装 [name/ver] 到您的电脑中。%n%n安装位置可以自选，建议放在 D 盘或 E 盘的文件夹里（不建议 C 盘）。安装完成后会在桌面创建快捷方式。
SelectDirLabel3=安装程序将安装 [name] 到下面的文件夹中。建议选择 D 盘或 E 盘（不建议 C 盘）：程序需要在安装目录里保存配置和日志。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"

[Files]
Source: "..\dist\CampusLogin.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"

; 默认不勾: 若用户还开着旧版便携 exe, 装完立刻启动会跑出两个守护
[Run]
Filename: "{app}\{#AppExe}"; Description: "立即启动 {#AppName}"; Flags: nowait postinstall skipifsilent unchecked

; config.json 存的是明文校园网密码, 卸载时不能留在盘上
[UninstallDelete]
Type: files; Name: "{app}\config.json"
Type: files; Name: "{app}\last_query_string.txt"
Type: files; Name: "{app}\campus_login.log"

[Code]
const
  DriveFixed = 3;
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  AutostartName = 'CampusLogin';
  DriveOrder = 'DEFGHIJKLMNOPQRSTUVWXYZ';

function GetDriveType(Root: String): Cardinal;
  external 'GetDriveTypeW@kernel32.dll stdcall';

var
  DefaultInstallDir: String;

function GetDefaultDir(Param: String): String;
begin
  Result := DefaultInstallDir;
end;

function StartsWith(const Text, Prefix: String): Boolean;
begin
  Result := CompareText(Copy(Text, 1, Length(Prefix)), Prefix) = 0;
end;

function IsSystemDrive(const Path: String): Boolean;
begin
  Result := StartsWith(Path, ExpandConstant('{sd}'));
end;

function NeedsAdminRights(const Dir: String): Boolean;
begin
  Result := StartsWith(Dir, ExpandConstant('{pf}')) or
            StartsWith(Dir, ExpandConstant('{pf32}')) or
            StartsWith(Dir, ExpandConstant('{win}'));
end;

function InitializeSetup: Boolean;
var
  I: Integer;
  Root: String;
begin
  for I := 1 to Length(DriveOrder) do begin
    Root := Copy(DriveOrder, I, 1) + ':\';
    if not IsSystemDrive(Root) and (GetDriveType(Root) = DriveFixed) then begin
      DefaultInstallDir := Root + 'CampusLogin';
      Result := True;
      Exit;
    end;
  end;
  DefaultInstallDir := ExpandConstant('{#FallbackDir}');
  Result := True;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir: String;
begin
  Result := True;
  if CurPageID <> wpSelectDir then
    Exit;
  Dir := ExpandConstant(WizardDirValue);
  if NeedsAdminRights(Dir) then
  begin
    MsgBox('不能安装到这个文件夹：它需要管理员权限，程序也无法在里面保存配置和日志。' + #13#10 +
           '请选择 D 盘或 E 盘下的文件夹，例如 D:\CampusLogin。', mbError, MB_OK);
    Result := False;
  end
  else if IsSystemDrive(Dir) then
    Result := MsgBox('不建议安装到 C 盘：重装或还原系统后会被清空，程序还要在安装目录里保存配置和日志。' + #13#10#13#10 +
                      '仍要安装到 C 盘吗？', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYes;
end;

// 开机自启由程序自己写进 HKCU Run, 卸载后要清掉, 否则每次登录都会去找已经不存在的 exe
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Cmd: String;
begin
  if (CurUninstallStep = usUninstall) and
     RegQueryStringValue(HKEY_CURRENT_USER, RunKey, AutostartName, Cmd) and
     (CompareText(RemoveQuotes(Cmd), ExpandConstant('{app}\CampusLogin.exe')) = 0) then
    RegDeleteValue(HKEY_CURRENT_USER, RunKey, AutostartName);
end;
