; Hell Harvest (formerly Twitch Drops Sentinel): per-user installer (Inno Setup 6.3 or newer).
; Build: ISCC.exe /DAppVersion=3.6.1 /DSourceDir="<staged release folder>" installer\HellHarvest.iss
; Add /DTEST_BUILD for the check build (no single-instance mutex, so it can install while a copy of the app runs).
; This file is UTF-8 without a BOM: Inno Setup 6.3+ reads that natively and no longer recommends a BOM.
; AppId below identifies the app to Windows for upgrades and uninstall. Never change it.

#ifndef AppVersion
  #error Pass the version: /DAppVersion=x.y.z
#endif
#ifndef SourceDir
  #error Pass the staged release folder: /DSourceDir=...
#endif

#define AppName "Hell Harvest"
#define AppExe "HellHarvest.exe"
; The ids up to 4.4.7 (docs/adr/007-rename-internal-ids.md): removed on upgrade and uninstall, still detected while running.
#define LegacyExe "TwitchDropsSentinel.exe"
#define AppUserModelID "Mortuis_V_Studio.TwitchDropsSentinel.Luna.v3_1"
#define RepoUrl "https://github.com/MortuisVMain/Hell-Harvest"

[Setup]
#ifdef TEST_BUILD
; The check build has an id of its own: tools/check_installer.ps1 installs and uninstalls it next to a real install without touching that install's entry.
AppId={{C18CC2FB-9B4A-4882-BA64-D61E372BB4C1}
#else
AppId={{18419608-0A2A-4C0A-9B06-78DA6D8F921C}
#endif
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=MortuisVMain
AppPublisherURL={#RepoUrl}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#RepoUrl}/releases
VersionInfoVersion={#AppVersion}.0
PrivilegesRequired=lowest
#ifdef TEST_BUILD
; A check build whose /DIR got lost must never land in a real install (2026-12-02 it did: a scratch script dropped the switch).
DefaultDirName={%TEMP}\hell-harvest-check-build
UsePreviousAppDir=no
#else
DefaultDirName={localappdata}\Programs\Hell Harvest
UsePreviousAppDir=yes
#endif
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\assets\app.ico
Compression=lzma2/ultra64
SolidCompression=yes
OutputDir=..
OutputBaseFilename=Hell_Harvest_Setup_v{#AppVersion}
CloseApplications=yes
RestartApplications=no
#ifndef TEST_BUILD
AppMutex=Global\HellHarvest_Mutex,Global\TwitchDropsSentinel_v3_Mutex
#endif

[Languages]
; The info pages are RTF with \uN escapes (plain ASCII): Inno reads a .txt as ANSI unless it has a BOM, and the studio rule is no BOM.
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"; InfoBeforeFile: "info_before_ru.rtf"; InfoAfterFile: "info_after_ru.rtf"
Name: "english"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "info_before_en.rtf"; InfoAfterFile: "info_after_en.rtf"

[CustomMessages]
russian.UninstallAskData=Удалить настройки и вход в аккаунты? Если оставить, они вернутся при следующей установке.
english.UninstallAskData=Delete settings and account sign-ins? If you keep them, they come back at the next install.
russian.MigrateTitle=Перенести настройки из старой папки
english.MigrateTitle=Move settings from the old folder
russian.MigrateDesc=Если вы пользовались версией из ZIP-архива, её настройки и входы в аккаунты можно взять с собой.
english.MigrateDesc=If you used the ZIP version, you can bring its settings and account sign-ins along.
russian.MigrateCheck=Перенести настройки и входы в аккаунты из папки:
english.MigrateCheck=Move settings and account sign-ins from this folder:
russian.MigrateReplace=Заменить файлы, которые уже есть в новой папке
english.MigrateReplace=Replace files that already exist in the new folder
russian.MigrateNote=Файлы копируются: старая папка остаётся как есть. Закройте старую копию программы, пока идёт установка.
english.MigrateNote=Files are copied: the old folder stays as it is. Close the old copy of the app while setup runs.
russian.MigratePick=Выберите папку со старой копией Hell Harvest (раньше Twitch Drops Sentinel)
english.MigratePick=Pick the folder with the old copy of Hell Harvest (formerly Twitch Drops Sentinel)
russian.MigrateBadFolder=В этой папке нет config.json и программы (HellHarvest.exe или TwitchDropsSentinel.exe). Выберите папку, куда вы распаковали ZIP-архив.
english.MigrateBadFolder=This folder has no config.json and no app exe (HellHarvest.exe or TwitchDropsSentinel.exe). Pick the folder where you unpacked the ZIP.
russian.DirNoAccess=Нет прав на запись в папку:%n%1%n%nУстановка идёт без прав администратора. Выберите папку в своём профиле, например:%n%2
english.DirNoAccess=You cannot write to this folder:%n%1%n%nSetup runs without administrator rights. Pick a folder in your own profile, for example:%n%2
russian.DirProtected=Папка защищена Windows:%n%1%n%nПрограмма работает без прав администратора и не сможет писать туда свои настройки и журнал, поэтому не запустится. Выберите папку в своём профиле, например:%n%2
english.DirProtected=This folder is protected by Windows:%n%1%n%nThe app runs without administrator rights and could not write its settings and log there, so it would not start. Pick a folder in your own profile, for example:%n%2
russian.DirHint=Лучше оставить предложенную папку в вашем профиле. Программа хранит рядом с собой настройки, входы в аккаунты и журнал и работает без прав администратора, поэтому папка должна быть доступна для записи. Подойдёт и своя папка, например D:\Programs\Hell Harvest. Program Files и папка Windows не подойдут: туда программа писать не сможет и не запустится.
english.DirHint=Best keep the suggested folder in your profile. The app keeps its settings, account sign-ins and log next to itself and runs without administrator rights, so the folder must be writable. A folder of your own works too, for example D:\Programs\Hell Harvest. Program Files and the Windows folder will not work: the app could not write there and would not start.
russian.MigrateSameFolder=Это папка, в которую ставится программа. Выберите старую папку.
english.MigrateSameFolder=This is the folder the app is being installed into. Pick the old folder.
russian.MigrateFailed=Не все файлы удалось скопировать (%1). Список файлов в журнале установки.
english.MigrateFailed=Some files could not be copied (%1). The setup log lists them.
russian.InstallNode=Установить Node.js LTS через winget (нужен для Раздач и Steam IDLE)
english.InstallNode=Install Node.js LTS with winget (needed for Giveaways and Steam IDLE)
russian.OpenGuide=Открыть подробную инструкцию в браузере
english.OpenGuide=Open the full guide in your browser
russian.MaintTitle=Помощник для системных исправлений
english.MaintTitle=Helper for system fixes
russian.MaintDesc=Необязательно: нужен только для исправлений, которым требуются права администратора.
english.MaintDesc=Optional: only needed for fixes that require administrator rights.
russian.MaintCheck=Разрешить Hell Harvest исправлять системные проблемы без запроса прав
english.MaintCheck=Allow Hell Harvest to fix system problems without asking for administrator rights
russian.MaintMemo=Что это: небольшая программа HellHarvestMaintenance.exe. Она ставится в папку Program Files и один раз просит права администратора (окно Windows).%n%nПосле этого Hell Harvest сможет по вашему запросу выполнять только два действия:%n- перезапустить службу Windows winnat, если Windows заняла порт программы (не чаще раза в 5 минут);%n- синхронизировать системные часы с сервером времени.%n%nНичего другого помощник сделать не может: для каждого действия создаётся своя задача планировщика, команды и пути он ни от кого не принимает и не трогает папку программы и ваш профиль. Его можно выключить в настройках программы (Настройки, Дополнительно) или удалить вместе с Hell Harvest.%n%nЕсли не включать: эти исправления будут каждый раз запрашивать права администратора у Windows.
english.MaintMemo=What it is: a small program, HellHarvestMaintenance.exe. It is placed in the Program Files folder and asks for administrator rights once (a Windows prompt).%n%nAfterwards Hell Harvest can, when you ask for it, do only these two things:%n- restart the Windows service winnat, when Windows has taken the app's port (at most once every 5 minutes);%n- synchronize the system clock with a time server.%n%nThe helper can do nothing else: each action has its own scheduled task, it accepts no commands or paths from anyone and does not touch the app folder or your profile. You can turn it off in the app settings (Settings, Advanced) or remove it together with Hell Harvest.%n%nIf you leave it off: these fixes ask Windows for administrator rights each time.
russian.OpenNodeSite=Открыть nodejs.org: там Node.js LTS (нужен для Раздач и Steam IDLE)
english.OpenNodeSite=Open nodejs.org to get Node.js LTS (needed for Giveaways and Steam IDLE)

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Everything of the staged release except the user-data templates and the portable launcher
; (the installer leaves no Mark-of-the-Web on installed files, so the launcher's unblock step is not needed).
Source: "{#SourceDir}\*"; DestDir: "{app}"; Excludes: "config.json,Trophies.md,Запустить_Hell_Harvest.bat"; Flags: ignoreversion recursesubdirs createallsubdirs
; User data: written only when absent and never removed by the uninstaller (the uninstall question decides).
Source: "{#SourceDir}\config.json"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "{#SourceDir}\Trophies.md"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

; The maintenance helper (HellHarvestMaintenance.exe) is part of the staged release root and is installed into {app} by the wildcard line above.

[Icons]
; The same AUMID as the running window, so a pinned shortcut groups with it on the taskbar.
; Not in the check build: /NOICONS does not skip these (the group page is disabled), so the check's install would take over
; the real install's "Hell Harvest.lnk" and its uninstall would delete it.
#ifndef TEST_BUILD
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "{#AppUserModelID}"; Check: not WizardNoIcons
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon
#endif

[Run]
; Node.js is needed by Giveaways and Steam IDLE. winget runs in a visible console (the window stays open when it fails);
; both exit codes (--scope user, then the machine install) land in the setup log. Silent setups skip it unless /INSTALLNODE=1 is given; without winget a link is offered.
Filename: "{cmd}"; Parameters: "/v:on /c ""winget install --id OpenJS.NodeJS.LTS -e --scope user --accept-package-agreements --accept-source-agreements & set ""RC=!errorlevel!"" & echo winget with --scope user: exit code !RC!>>""%TEMP%\tds-winget.log"" & if !RC! neq 0 (echo. & echo Retrying without --scope: this installs for all users and Windows asks for permission. & winget install --id OpenJS.NodeJS.LTS -e --accept-package-agreements --accept-source-agreements & set ""RC=!errorlevel!"" & echo winget without --scope: exit code !RC!>>""%TEMP%\tds-winget.log"" & if !RC! neq 0 (echo. & echo winget failed. & pause)) & exit /b !RC!"""; Description: "{cm:InstallNode}"; Flags: postinstall skipifsilent waituntilterminated; Check: OfferNodeWinget
Filename: "{cmd}"; Parameters: "/v:on /c ""winget install --id OpenJS.NodeJS.LTS -e --scope user --accept-package-agreements --accept-source-agreements & set ""RC=!errorlevel!"" & echo winget with --scope user: exit code !RC!>>""%TEMP%\tds-winget.log"" & if !RC! neq 0 (echo. & echo Retrying without --scope: this installs for all users and Windows asks for permission. & winget install --id OpenJS.NodeJS.LTS -e --accept-package-agreements --accept-source-agreements & set ""RC=!errorlevel!"" & echo winget without --scope: exit code !RC!>>""%TEMP%\tds-winget.log"") & exit /b !RC!"""; Flags: waituntilterminated; Check: NodeBySwitch
Filename: "https://nodejs.org/en/download"; Description: "{cm:OpenNodeSite}"; Flags: postinstall shellexec skipifsilent unchecked; Check: OfferNodeLink
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
; The guide for the installer language, checked by default; opens in the default browser and never runs in a silent setup.
Filename: "{#RepoUrl}/blob/main/docs/%D0%98%D0%9D%D0%A1%D0%A2%D0%A0%D0%A3%D0%9A%D0%A6%D0%98%D0%AF.md"; Description: "{cm:OpenGuide}"; Languages: russian; Flags: shellexec nowait postinstall skipifsilent
Filename: "{#RepoUrl}/blob/main/docs/GUIDE.md"; Description: "{cm:OpenGuide}"; Languages: english; Flags: shellexec nowait postinstall skipifsilent

; The helper's scheduled tasks and Program Files copy are removed in [Code] (RemoveMaintenanceHelper at usUninstall):
; an [UninstallRun] Check is evaluated at install time, before the marker exists, so it cannot see the marker.

[InstallDelete]
; Shortcuts of the old product name: an upgrade must not leave a second, stale icon next to the new one.
Type: files; Name: "{autoprograms}\Twitch Drops Sentinel.lnk"
Type: files; Name: "{autodesktop}\Twitch Drops Sentinel.lnk"
; Leftovers of the built-in updater: a pending .update would replace the new exe with the old one at the next start.
Type: files; Name: "{app}\TwitchDropsSentinel.update"
Type: files; Name: "{app}\TwitchDropsSentinel.exe.old"
Type: files; Name: "{app}\HellHarvest.update"
Type: files; Name: "{app}\HellHarvest.exe.old"
; The exe of 4.4.7 and older: its autostart value moves to {#AppExe} in MigrateAutostart, its shortcuts are rewritten by [Icons].
Type: files; Name: "{app}\{#LegacyExe}"
Type: filesandordirs; Name: "{app}\_staging"
; Program folders that are replaced as a whole (the bundle has hashed file names, bytecode caches go stale).
Type: filesandordirs; Name: "{app}\dist"
Type: filesandordirs; Name: "{app}\core\__pycache__"

[UninstallDelete]
; Program files that the app or its updater added after the install, and runtime output that is not user data.
Type: filesandordirs; Name: "{app}\portable_runtime"
Type: filesandordirs; Name: "{app}\dist"
Type: filesandordirs; Name: "{app}\assets"
Type: filesandordirs; Name: "{app}\steam_idle"
Type: filesandordirs; Name: "{app}\_staging"
Type: filesandordirs; Name: "{app}\core\__pycache__"
Type: filesandordirs; Name: "{app}\core\steam_idle"
Type: filesandordirs; Name: "{app}\core\lang"
Type: files; Name: "{app}\core\*.py"
Type: files; Name: "{app}\TwitchDropsSentinel.update"
Type: files; Name: "{app}\TwitchDropsSentinel.exe.old"
Type: files; Name: "{app}\HellHarvest.update"
Type: files; Name: "{app}\HellHarvest.exe.old"
Type: files; Name: "{app}\{#LegacyExe}"
Type: files; Name: "{app}\uninstall-ids.txt"
Type: files; Name: "{app}\HellHarvestMaintenance.exe"
Type: filesandordirs; Name: "{app}\giveaways_engine\node_modules"
Type: filesandordirs; Name: "{app}\giveaways_engine\dist"
Type: filesandordirs; Name: "{app}\giveaways_engine\src"
Type: files; Name: "{app}\giveaways_engine\*.js"
Type: files; Name: "{app}\giveaways_engine\*.json"
Type: files; Name: "{app}\giveaways_engine\*.cmd"
Type: files; Name: "{app}\giveaways_engine\*.md"
Type: files; Name: "{app}\giveaways_engine\LICENSE"
Type: files; Name: "{app}\giveaways_engine\ClaimOutput_*.log"
Type: files; Name: "{app}\*.log"
Type: files; Name: "{app}\*.log.old"
Type: files; Name: "{app}\core\sentinel_service.log*"

[Registry]
; The app registers hellharvest:// for the current user when it starts (a click on its problem toast opens the health center); remove it with the app.
; Not in the check build either: its uninstall would remove the scheme of the real install.
#ifndef TEST_BUILD
Root: HKCU; Subkey: "Software\Classes\hellharvest"; ValueType: none; Flags: uninsdeletekey
#endif

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  { the enabled/disabled state Task Manager keeps for each Run value }
  ApprovedKey = 'Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run';
  RunValue = 'HellHarvest';
  LegacyRunValue = 'TwitchDropsSentinel';
  SchedulerTask = 'HellHarvestGiveaways';
  LegacySchedulerTask = 'FreeGamesClaimerStudio';
  { next to this uninstaller: it removes the new names too, so the app may use them (an uninstaller of 4.4.7 and older knows only the old ones) }
  IdsMarker = 'uninstall-ids.txt';

var
  DeleteUserData: Boolean;
  AskAboutData: Boolean;
  MaintPage: TWizardPage;
  MaintCheck: TNewCheckBox;
  MaintMemo: TNewMemo;

{ /KEEPDATA=1 keeps, /KEEPDATA=0 deletes; anything else is -1 (not given). }
function KeepDataSwitch: Integer;
var
  I: Integer;
  Arg: String;
begin
  Result := -1;
  for I := 1 to ParamCount do
  begin
    Arg := Uppercase(ParamStr(I));
    if Arg = '/KEEPDATA=1' then Result := 1
    else if Arg = '/KEEPDATA=0' then Result := 0;
  end;
end;

{ /NAME=value switch of the setup command line ('' when not given); surrounding quotes are dropped. }
function SwitchValue(const Name: String): String;
var
  I: Integer;
  Arg, Prefix: String;
begin
  Result := '';
  Prefix := '/' + Uppercase(Name) + '=';
  for I := 1 to ParamCount do
  begin
    Arg := ParamStr(I);
    if Pos(Prefix, Uppercase(Arg)) = 1 then
      Result := Trim(RemoveQuotes(Copy(Arg, Length(Prefix) + 1, MaxInt)));
  end;
end;

{ ---- Move settings from an unpacked ZIP copy (fresh installs only; files are copied, never moved) ---- }
var
  MigratePage: TWizardPage;
  MigrateCheck, MigrateReplace: TNewCheckBox;
  MigrateEdit: TNewEdit;
  MigrateBrowse: TNewButton;
  MigrateNote: TNewStaticText;
  DirHint: TNewStaticText;
  MigrateFresh: Boolean;
  MigrateOverwrite: Boolean;
  MigrateCopied, MigrateSkipped, MigrateFailed: Integer;

{ A fresh install has no uninstall entry yet; an upgrade over an installed copy has one. }
function IsFreshInstall: Boolean;
begin
  Result := not RegKeyExists(HKCU,
    ExpandConstant('Software\Microsoft\Windows\CurrentVersion\Uninstall\{#SetupSetting("AppId")}_is1'));
end;

function SamePath(const A, B: String): Boolean;
begin
  Result := CompareText(RemoveBackslash(ExpandFileName(A)), RemoveBackslash(ExpandFileName(B))) = 0;
end;

function IsOldCopy(const Dir: String): Boolean;
begin
  Result := (Dir <> '') and (FileExists(AddBackslash(Dir) + '{#AppExe}') or FileExists(AddBackslash(Dir) + '{#LegacyExe}'))
    and FileExists(AddBackslash(Dir) + 'config.json');
end;

{ '' when the folder can be used as the source, else the name of the custom message that says why not. }
function MigrationProblem(const Source, Target: String): String;
begin
  Result := '';
  if SamePath(Source, Target) then
    Result := 'MigrateSameFolder'
  else if not IsOldCopy(Source) then
    Result := 'MigrateBadFolder';
end;

{ The folder itself and its direct subfolders; of several copies the last by name wins (the newest version number). }
procedure ScanRoot(const Root: String; var Found: String);
var
  FindRec: TFindRec;
  Sub: String;
begin
  if (Root = '') or not DirExists(Root) then
    Exit;
  if IsOldCopy(Root) then
    Found := Root;
  if FindFirst(AddBackslash(Root) + '*', FindRec) then
  try
    repeat
      if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) and (FindRec.Name <> '.') and (FindRec.Name <> '..') then
      begin
        Sub := AddBackslash(Root) + FindRec.Name;
        if IsOldCopy(Sub) then
          Found := Sub;
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

{ Desktop, Downloads, Documents, one level deep; the first place with a copy decides. }
function FindOldCopy: String;
begin
  Result := '';
  ScanRoot(ExpandConstant('{userdesktop}'), Result);
  if Result = '' then
    ScanRoot(AddBackslash(GetEnv('USERPROFILE')) + 'Downloads', Result);
  if Result = '' then
    ScanRoot(ExpandConstant('{userdocs}'), Result);
end;

{ True for a junction or symlink (reparse point): its own entry carries the attribute. }
function IsLink(const Path: String): Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if FindFirst(RemoveBackslash(Path), FindRec) then
  try
    Result := FindRec.Attributes and $400 <> 0;
  finally
    FindClose(FindRec);
  end;
end;

{ True when any part of Rel below Root (a folder on the way, or the item itself) is a link. }
function PathHasLink(const Root, Rel: String): Boolean;
var
  Rest, Current: String;
  P: Integer;
begin
  Result := False;
  Current := RemoveBackslash(Root);
  Rest := Rel;
  while Rest <> '' do
  begin
    P := Pos('\', Rest);
    if P = 0 then
    begin
      Current := Current + '\' + Rest;
      Rest := '';
    end
    else
    begin
      Current := Current + '\' + Copy(Rest, 1, P - 1);
      Rest := Copy(Rest, P + 1, MaxInt);
    end;
    if IsLink(Current) then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

procedure MigrateFile(const SrcRoot, DstRoot, Rel: String);
var
  Src, Dst: String;
begin
  Src := AddBackslash(SrcRoot) + Rel;
  Dst := AddBackslash(DstRoot) + Rel;
  if not FileExists(Src) then
    Exit;
  if PathHasLink(SrcRoot, Rel) then
  begin
    Log('Migrate: skipped (link, not followed) ' + Src);
    Exit;
  end;
  if FileExists(Dst) and not MigrateOverwrite then
  begin
    Log('Migrate: skipped (already exists) ' + Dst);
    MigrateSkipped := MigrateSkipped + 1;
  end
  else if not ForceDirectories(ExtractFileDir(Dst)) then
  begin
    Log('Migrate: FAILED, cannot create the folder of ' + Dst);
    MigrateFailed := MigrateFailed + 1;
  end
  else if CopyFile(Src, Dst, False) then
  begin
    Log('Migrate: copied ' + Src + ' -> ' + Dst);
    MigrateCopied := MigrateCopied + 1;
  end
  else
  begin
    Log('Migrate: FAILED to copy ' + Src + ' -> ' + Dst);
    MigrateFailed := MigrateFailed + 1;
  end;
end;

{ Files of one folder that match the mask (no subfolders). }
procedure MigrateMask(const SrcRoot, DstRoot, Mask: String);
var
  FindRec: TFindRec;
begin
  if FindFirst(AddBackslash(SrcRoot) + Mask, FindRec) then
  try
    repeat
      if FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
        MigrateFile(SrcRoot, DstRoot, FindRec.Name);
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

{ A folder with everything inside (junctions and symlinks are not followed). }
procedure MigrateTree(const SrcRoot, DstRoot, Rel: String);
var
  FindRec: TFindRec;
  Dir: String;
begin
  Dir := AddBackslash(SrcRoot) + Rel;
  if not DirExists(Dir) then
    Exit;
  if PathHasLink(SrcRoot, Rel) then
  begin
    Log('Migrate: skipped (link, not followed) ' + Dir);
    Exit;
  end;
  if FindFirst(AddBackslash(Dir) + '*', FindRec) then
  try
    repeat
      if (FindRec.Name <> '.') and (FindRec.Name <> '..') then
      begin
        if FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
          MigrateTree(SrcRoot, DstRoot, AddBackslash(Rel) + FindRec.Name)
        else
          MigrateFile(SrcRoot, DstRoot, AddBackslash(Rel) + FindRec.Name);
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

procedure UpdateMigrateControls;
begin
  MigrateEdit.Enabled := MigrateCheck.Checked;
  MigrateBrowse.Enabled := MigrateCheck.Checked;
  MigrateReplace.Enabled := MigrateCheck.Checked;
end;

procedure MigrateCheckClick(Sender: TObject);
begin
  UpdateMigrateControls;
end;

procedure MigrateBrowseClick(Sender: TObject);
var
  Dir: String;
begin
  Dir := MigrateEdit.Text;
  if BrowseForFolder(CustomMessage('MigratePick'), Dir, False) then
    MigrateEdit.Text := Dir;
end;

function MigrateSource: String;
begin
  Result := RemoveBackslash(RemoveQuotes(Trim(MigrateEdit.Text)));
end;

procedure InitializeWizard;
var
  Given, Found: String;
begin
  DeleteFile(ExpandConstant('{%TEMP}\tds-winget.log'));
  MigrateFresh := IsFreshInstall;
  Given := SwitchValue('MIGRATEFROM');
  Found := '';
  if MigrateFresh and (Given = '') then
  begin
    Found := GetPreviousData('MigrateFrom', '');
    if not IsOldCopy(Found) then
      Found := '';
    { a silent setup copies only from a folder it was told about }
    if (Found = '') and not WizardSilent then
      Found := FindOldCopy;
  end;

  { why the folder matters: the app writes next to itself and runs without admin rights }
  DirHint := TNewStaticText.Create(WizardForm);
  DirHint.Parent := WizardForm.SelectDirPage;
  DirHint.Left := WizardForm.DirEdit.Left;
  DirHint.Top := WizardForm.DirEdit.Top + WizardForm.DirEdit.Height + ScaleY(14);
  DirHint.Width := WizardForm.DirBrowseButton.Left + WizardForm.DirBrowseButton.Width - WizardForm.DirEdit.Left;
  DirHint.AutoSize := False;
  DirHint.WordWrap := True;
  DirHint.Height := WizardForm.DiskSpaceLabel.Top - DirHint.Top - ScaleY(6);
  DirHint.Caption := CustomMessage('DirHint');

  MigratePage := CreateCustomPage(wpSelectDir, CustomMessage('MigrateTitle'), CustomMessage('MigrateDesc'));

  MigrateCheck := TNewCheckBox.Create(MigratePage);
  MigrateCheck.Parent := MigratePage.Surface;
  MigrateCheck.Left := 0;
  MigrateCheck.Top := 0;
  MigrateCheck.Width := MigratePage.SurfaceWidth;
  MigrateCheck.Caption := CustomMessage('MigrateCheck');
  MigrateCheck.OnClick := @MigrateCheckClick;

  MigrateBrowse := TNewButton.Create(MigratePage);
  MigrateBrowse.Parent := MigratePage.Surface;
  MigrateBrowse.Width := ScaleX(90);
  MigrateBrowse.Height := ScaleY(23);
  MigrateBrowse.Left := MigratePage.SurfaceWidth - MigrateBrowse.Width;
  MigrateBrowse.Top := MigrateCheck.Top + MigrateCheck.Height + ScaleY(6);
  MigrateBrowse.Caption := WizardForm.DirBrowseButton.Caption;
  MigrateBrowse.OnClick := @MigrateBrowseClick;

  MigrateEdit := TNewEdit.Create(MigratePage);
  MigrateEdit.Parent := MigratePage.Surface;
  MigrateEdit.Left := 0;
  MigrateEdit.Top := MigrateBrowse.Top;
  MigrateEdit.Width := MigrateBrowse.Left - ScaleX(8);

  MigrateReplace := TNewCheckBox.Create(MigratePage);
  MigrateReplace.Parent := MigratePage.Surface;
  MigrateReplace.Left := 0;
  MigrateReplace.Top := MigrateBrowse.Top + MigrateBrowse.Height + ScaleY(14);
  MigrateReplace.Width := MigratePage.SurfaceWidth;
  MigrateReplace.Caption := CustomMessage('MigrateReplace');

  MigrateNote := TNewStaticText.Create(MigratePage);
  MigrateNote.Parent := MigratePage.Surface;
  MigrateNote.Left := 0;
  MigrateNote.Top := MigrateReplace.Top + MigrateReplace.Height + ScaleY(14);
  MigrateNote.Width := MigratePage.SurfaceWidth;
  MigrateNote.AutoSize := False;
  MigrateNote.WordWrap := True;
  MigrateNote.Height := ScaleY(48);
  MigrateNote.Caption := CustomMessage('MigrateNote');

  if Given <> '' then
    MigrateEdit.Text := Given
  else
    MigrateEdit.Text := Found;
  MigrateCheck.Checked := MigrateEdit.Text <> '';
  MigrateReplace.Checked := SwitchValue('MIGRATEREPLACE') = '1';
  UpdateMigrateControls;

  { the consent page of the maintenance helper: what it can do, and what is lost without it }
  MaintPage := CreateCustomPage(wpSelectTasks, CustomMessage('MaintTitle'), CustomMessage('MaintDesc'));
  MaintCheck := TNewCheckBox.Create(MaintPage);
  MaintCheck.Parent := MaintPage.Surface;
  MaintCheck.Left := 0;
  MaintCheck.Top := 0;
  MaintCheck.Width := MaintPage.SurfaceWidth;
  MaintCheck.Caption := CustomMessage('MaintCheck');
  { a silent setup never asks Windows for administrator rights unless told to }
  MaintCheck.Checked := (not WizardSilent) or (SwitchValue('MAINTENANCEHELPER') = '1');
  MaintMemo := TNewMemo.Create(MaintPage);
  MaintMemo.Parent := MaintPage.Surface;
  MaintMemo.Left := 0;
  MaintMemo.Top := MaintCheck.Top + MaintCheck.Height + ScaleY(10);
  MaintMemo.Width := MaintPage.SurfaceWidth;
  MaintMemo.Height := MaintPage.SurfaceHeight - MaintMemo.Top;
  MaintMemo.ReadOnly := True;
  MaintMemo.ScrollBars := ssVertical;
  MaintMemo.WordWrap := True;
  MaintMemo.Text := CustomMessage('MaintMemo');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = MigratePage.ID) and not MigrateFresh;
end;

{ True when a file can be created in Dir or, if it does not exist yet, in its nearest existing parent }
function DirWritable(const Dir: String): Boolean;
var
  Probe: String;
begin
  Probe := RemoveBackslash(Dir);
  while (Probe <> '') and not DirExists(Probe) do
  begin
    if ExtractFileDir(Probe) = Probe then Break;
    Probe := ExtractFileDir(Probe);
  end;
  Probe := AddBackslash(Probe) + 'tds-write-check-' + GetDateTimeString('hhnnsszzz', #0, #0) + '.tmp';
  Result := SaveStringToFile(Probe, '', False);
  if Result and not DeleteFile(Probe) then
    Log('Could not delete the write check file ' + Probe);
end;

function UnderFolder(Dir, Root: String): Boolean;
begin
  Root := AddBackslash(Lowercase(Root));
  Result := (Root <> '\') and (Pos(Root, AddBackslash(Lowercase(Dir))) = 1);
end;

function ProtectedDir(Dir: String): Boolean;
begin
  { an elevated setup can write here, but the app always runs as the user and could not: it would fail on every start }
  Result := UnderFolder(Dir, ExpandConstant('{commonpf64}')) or UnderFolder(Dir, ExpandConstant('{commonpf32}'))
    or UnderFolder(Dir, ExpandConstant('{win}'));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Problem: String;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and ProtectedDir(WizardDirValue) then
  begin
    Log('Folder protected by Windows, the app could not write there: ' + WizardDirValue);
    if not WizardSilent then
      MsgBox(FmtMessage(CustomMessage('DirProtected'), [WizardDirValue, ExpandConstant('{localappdata}\Programs\{#AppName}')]), mbError, MB_OK);
    Result := False;
    Exit;
  end;
  if (CurPageID = wpSelectDir) and not IsAdminInstallMode and not DirWritable(WizardDirValue) then
  begin
    { without this the copy step fails with a bare "Access denied" after the user has clicked through every page }
    Log('Folder not writable: ' + WizardDirValue);
    if not WizardSilent then
      MsgBox(FmtMessage(CustomMessage('DirNoAccess'), [WizardDirValue, ExpandConstant('{localappdata}\Programs\{#AppName}')]), mbError, MB_OK);
    Result := False;
    Exit;
  end;
  if (CurPageID = MigratePage.ID) and MigrateCheck.Checked then
  begin
    Problem := MigrationProblem(MigrateSource, RemoveBackslash(WizardDirValue));
    if Problem <> '' then
    begin
      if WizardSilent then
      begin
        { nobody to ask: say why in the log and install without migrating (a "False" here would abort the whole setup) }
        Log('Migrate: skipped, ' + Problem + ' (' + MigrateSource + ')');
        MigrateCheck.Checked := False;
      end
      else
      begin
        MsgBox(CustomMessage(Problem), mbError, MB_OK);
        Result := False;
      end;
    end;
  end;
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  { remembers the last folder used }
  if MigrateFresh and MigrateCheck.Checked and (MigrateSource <> '') then
    SetPreviousData(PreviousDataKey, 'MigrateFrom', MigrateSource);
end;

procedure RunMigration;
var
  Target, Source, Problem: String;
begin
  if not MigrateFresh then
  begin
    if SwitchValue('MIGRATEFROM') <> '' then
      Log('Migrate: ignored, an installed copy is being upgraded');
    Exit;
  end;
  if not MigrateCheck.Checked then
  begin
    Log('Migrate: not requested');
    Exit;
  end;
  Source := MigrateSource;
  Target := RemoveBackslash(ExpandConstant('{app}'));
  Problem := MigrationProblem(Source, Target);
  if Problem <> '' then
  begin
    Log('Migrate: skipped, ' + Problem + ' (' + Source + ')');
    Exit;
  end;
  MigrateOverwrite := MigrateReplace.Checked;
  MigrateCopied := 0;
  MigrateSkipped := 0;
  MigrateFailed := 0;
  Log(Format('Migrate: from %s to %s, replace existing = %d', [Source, Target, Ord(MigrateOverwrite)]));

  { the user data the app keeps next to its exe (the same list the uninstaller can delete) }
  MigrateFile(Source, Target, 'config.json');
  MigrateFile(Source, Target, 'Trophies.md');
  MigrateFile(Source, Target, 'cookies.jar');
  MigrateFile(Source, Target, 'core\settings.json');
  MigrateFile(Source, Target, 'core\cookies.jar');
  MigrateMask(Source, Target, 'steam_idle_*.json');
  MigrateTree(Source, Target, 'data');
  MigrateTree(Source, Target, 'giveaways_engine\data');

  Log(Format('Migrate: done, %d copied, %d skipped, %d failed', [MigrateCopied, MigrateSkipped, MigrateFailed]));
  if (MigrateFailed > 0) and not WizardSilent then
    MsgBox(FmtMessage(CustomMessage('MigrateFailed'), [IntToStr(MigrateFailed)]), mbError, MB_OK);
end;

{ ---- Node.js (Giveaways and Steam IDLE need it) ---- }
function NodeFound: Boolean;
begin
  Result := (FileSearch('node.exe', GetEnv('PATH')) <> '')
    or FileExists(ExpandConstant('{commonpf64}\nodejs\node.exe'))
    or FileExists(ExpandConstant('{commonpf32}\nodejs\node.exe'))
    or FileExists(ExpandConstant('{localappdata}\Programs\nodejs\node.exe'));
end;

function WingetFound: Boolean;
begin
  Result := (FileSearch('winget.exe', GetEnv('PATH')) <> '')
    or FileExists(ExpandConstant('{localappdata}\Microsoft\WindowsApps\winget.exe'));
end;

{ finish page: a ticked item that installs Node.js, only when it is missing and winget can do it }
function OfferNodeWinget: Boolean;
begin
  Result := (not NodeFound) and WingetFound;
end;

{ finish page: without winget, only a pointer to nodejs.org }
function OfferNodeLink: Boolean;
begin
  Result := (not NodeFound) and (not WingetFound);
end;

{ a silent setup installs Node.js only when asked with /INSTALLNODE=1 }
function NodeBySwitch: Boolean;
begin
  Result := WizardSilent and (SwitchValue('INSTALLNODE') = '1') and (not NodeFound) and WingetFound;
end;

{ The winget command lines write their exit codes to this file; setup copies them into its log when it ends. }
function WingetLogPath: String;
begin
  Result := ExpandConstant('{%TEMP}\tds-winget.log');
end;

procedure DeinitializeSetup;
var
  Lines: TArrayOfString;
  I: Integer;
begin
  if FileExists(WingetLogPath) then
  begin
    if LoadStringsFromFile(WingetLogPath, Lines) then
      for I := 0 to GetArrayLength(Lines) - 1 do
        Log('Node.js ' + Trim(Lines[I]))
    else
      Log('Node.js: could not read ' + WingetLogPath);
    DeleteFile(WingetLogPath);
  end;
end;

procedure LogNodeState;
begin
  Log(Format('Node.js check: node.exe found = %d, winget found = %d, silent = %d, /INSTALLNODE=%s', [Ord(NodeFound), Ord(WingetFound), Ord(WizardSilent), SwitchValue('INSTALLNODE')]));
  if WizardSilent and (not NodeFound) and (not NodeBySwitch) then
    Log('Node.js is missing; a silent setup installs it only with /INSTALLNODE=1 and winget present');
end;

{ Command with this folder's old exe replaced by the new one (arguments kept), or '' when it does not start the old exe here. }
function RepointCommand(const Command: String): String;
var
  Legacy: String;
  P: Integer;
begin
  Result := '';
  Legacy := AddBackslash(ExpandConstant('{app}')) + '{#LegacyExe}';
  P := Pos(Lowercase(Legacy), Lowercase(Command));
  if P = 0 then
    Exit;
  Result := Command;
  Delete(Result, P, Length(Legacy));
  Insert(AddBackslash(ExpandConstant('{app}')) + '{#AppExe}', Result, P);
end;

{ The autostart value of 4.4.7 and older moves to the new name with its enabled state; only when it starts this folder's old exe.
  When the new name already starts another copy, this folder keeps its autostart under the old name, re-pointed to the new exe. }
procedure MigrateAutostart;
var
  Command, NewCommand, Current: String;
  State: AnsiString;
  HasCurrent: Boolean;
begin
  HasCurrent := RegQueryStringValue(HKCU, RunKey, RunValue, Current);
  if HasCurrent and (RepointCommand(Current) <> '') then
  begin
    Current := RepointCommand(Current);
    if RegWriteStringValue(HKCU, RunKey, RunValue, Current) then
      Log('Autostart value ' + RunValue + ' re-pointed to {#AppExe}')
    else
      Log('Could not re-point the autostart value ' + RunValue);
  end;
  if not RegQueryStringValue(HKCU, RunKey, LegacyRunValue, Command) then
    Exit;
  NewCommand := RepointCommand(Command);
  if NewCommand = '' then
  begin
    Log('Autostart value ' + LegacyRunValue + ' starts another copy, left as is: ' + Command);
    Exit;
  end;
  if HasCurrent and (Pos(Lowercase(AddBackslash(ExpandConstant('{app}'))), Lowercase(Current)) = 0) then
  begin
    if RegWriteStringValue(HKCU, RunKey, LegacyRunValue, NewCommand) then
      Log('Autostart value ' + RunValue + ' starts another copy; ' + LegacyRunValue + ' kept and re-pointed: ' + NewCommand)
    else
      Log('Could not re-point the autostart value ' + LegacyRunValue);
    Exit;
  end;
  if not HasCurrent then
  begin
    if not RegWriteStringValue(HKCU, RunKey, RunValue, NewCommand) then
    begin
      Log('Could not write the autostart value ' + RunValue + '; the old one is kept');
      Exit;
    end;
    if RegQueryBinaryValue(HKCU, ApprovedKey, LegacyRunValue, State) then
      if not RegWriteBinaryValue(HKCU, ApprovedKey, RunValue, State) then
        Log('Could not copy the autostart state to ' + RunValue);
  end;
  if not RegDeleteValue(HKCU, RunKey, LegacyRunValue) then
    Log('Could not remove the autostart value ' + LegacyRunValue);
  if RegValueExists(HKCU, ApprovedKey, LegacyRunValue) then
    RegDeleteValue(HKCU, ApprovedKey, LegacyRunValue);
  Log('Autostart value ' + LegacyRunValue + ' moved to ' + RunValue + ': ' + NewCommand);
end;

{ True when the user ticked the helper (the check build never installs it). }
function MaintenanceWanted: Boolean;
begin
#ifdef TEST_BUILD
  Result := False;
#else
  Result := MaintCheck.Checked;
#endif
end;

{ The marker setup or the app writes (not elevated) into the app's data folder after the helper installed. }
function MaintenanceMarker: String;
begin
  Result := AddBackslash(ExpandConstant('{app}')) + 'data\maintenance_helper.json';
end;

function MaintenanceHelperInstalled: Boolean;
begin
  Result := FileExists(MaintenanceMarker);
end;

{ One Windows administrator prompt; a declined prompt is only logged and the install goes on. }
procedure InstallMaintenanceHelper;
var
  Exe, AppDir: String;
  Code: Integer;
begin
  if not MaintenanceWanted then Exit;
  AppDir := ExpandConstant('{app}');
  Exe := AddBackslash(AppDir) + 'HellHarvestMaintenance.exe';
  if not FileExists(Exe) then
  begin
    Log('Maintenance helper not installed: ' + Exe + ' is missing from the setup');
    Exit;
  end;
  Code := 0;
  { the helper takes no path: it only copies itself to Program Files and registers its tasks }
  if ShellExec('runas', Exe, '--install', ExpandConstant('{sys}'), SW_HIDE, ewWaitUntilTerminated, Code) then
  begin
    Log(Format('Maintenance helper install finished with exit code %d', [Code]));
    if Code = 0 then
    begin
      ForceDirectories(ExtractFileDir(MaintenanceMarker));
      if not SaveStringToFile(MaintenanceMarker, '{"installed":true}', False) then
        Log('Could not write ' + MaintenanceMarker);
    end;
  end
  else
    Log(Format('Maintenance helper not installed: the administrator prompt was declined or failed (error %d); setup continues', [Code]));
end;

{ At uninstall time, before the files go: only when the marker says it was installed, never in the check build (no administrator prompt there).
  A declined prompt is logged and the uninstall goes on; the helper can also be removed in Settings. }
procedure RemoveMaintenanceHelper;
var
  Exe: String;
  Code: Integer;
begin
#ifndef TEST_BUILD
  if not MaintenanceHelperInstalled then Exit;
  Exe := AddBackslash(ExpandConstant('{app}')) + 'HellHarvestMaintenance.exe';
  if not FileExists(Exe) then
  begin
    Log('Maintenance helper not removed: ' + Exe + ' is missing');
    Exit;
  end;
  Code := 0;
  if ShellExec('runas', Exe, '--uninstall', ExpandConstant('{sys}'), SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0) then
  begin
    if not DeleteFile(MaintenanceMarker) then
      Log('Could not delete ' + MaintenanceMarker);
  end
  else
    Log(Format('Maintenance helper not removed (declined or failed, code %d); uninstall continues', [Code]));
#endif
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  { before the program files go in: the template config.json is written only when none exists }
  if CurStep = ssInstall then
    RunMigration
  else if CurStep = ssPostInstall then
  begin
    MigrateAutostart;
    if not SaveStringToFile(AddBackslash(ExpandConstant('{app}')) + IdsMarker, '2', False) then
      Log('Could not write ' + IdsMarker + '; the app keeps the old autostart and task names');
    LogNodeState;
    InstallMaintenanceHelper;
  end;
end;

function InitializeUninstall: Boolean;
begin
  Result := True;
  AskAboutData := False;
  case KeepDataSwitch of
    1: DeleteUserData := False;
    0: DeleteUserData := True;
  else
    begin
      { no switch: silent runs keep the data; interactive runs ask after the standard "remove?" confirmation }
      DeleteUserData := False;
      AskAboutData := not UninstallSilent;
    end;
  end;
end;

procedure RemoveAutostartValue(const Name: String);
var
  Command: String;
begin
  { only the app's own value, and only when it points into this install folder }
  if RegQueryStringValue(HKCU, RunKey, Name, Command) then
  begin
    if Pos(Lowercase(AddBackslash(ExpandConstant('{app}'))), Lowercase(Command)) > 0 then
    begin
      if RegDeleteValue(HKCU, RunKey, Name) then
        Log('Removed autostart value ' + Name)
      else
        Log('Could not remove autostart value ' + Name);
      if RegValueExists(HKCU, ApprovedKey, Name) then
        RegDeleteValue(HKCU, ApprovedKey, Name);
    end
    else
      Log('Autostart value points elsewhere, left as is: ' + Command);
  end;
end;

procedure RemoveOwnAutostart;
begin
  RemoveAutostartValue(RunValue);
  RemoveAutostartValue(LegacyRunValue);
end;

procedure RemoveOwnSchedulerTask;
var
  Root, Script: String;
  ResultCode: Integer;
begin
  { the giveaways schedule is a Task Scheduler task whose action points into the install folder. Its name is
    SchedulerTask plus a hash of the install folder (4.4.7 and older: LegacySchedulerTask plus the hash; 3.7.0 and older:
    LegacySchedulerTask alone, shared by every install), so every task of both families is checked and only those pointing here are removed }
  Root := AddBackslash(ExpandConstant('{app}'));
  StringChangeEx(Root, '''', '''''', True);
  Script := 'foreach ($t in @(Get-ScheduledTask -TaskName ''' + SchedulerTask + '*'',''' + LegacySchedulerTask + '*'' -ErrorAction SilentlyContinue)) { ' +
    '$hit = $false; foreach ($a in $t.Actions) { ' +
    'if ((([string]$a.Execute + '' '' + [string]$a.Arguments).IndexOf(''' + Root + ''', [StringComparison]::OrdinalIgnoreCase)) -ge 0) { $hit = $true } } ' +
    'if ($hit) { Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Confirm:$false } }';
  if Exec('powershell.exe', '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' + Script + '"',
          '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Log(Format('Scheduler task check finished with code %d', [ResultCode]))
  else
    Log('Could not run PowerShell to check the scheduler task: ' + SysErrorMessage(ResultCode));
end;

procedure DeleteByMask(const Dir, Mask: String);
var
  FindRec: TFindRec;
begin
  if FindFirst(AddBackslash(Dir) + Mask, FindRec) then
  try
    repeat
      if FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0 then
        if not DeleteFile(AddBackslash(Dir) + FindRec.Name) then
          Log('Could not delete ' + AddBackslash(Dir) + FindRec.Name);
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

procedure DeleteDir(const Path: String);
begin
  if DirExists(Path) then
    if not DelTree(Path, True, True, True) then
      Log('Could not delete ' + Path);
end;

procedure DeleteUserDataFiles;
var
  App: String;
begin
  App := AddBackslash(ExpandConstant('{app}'));
  DeleteFile(App + 'config.json');
  DeleteFile(App + 'Trophies.md');
  DeleteFile(App + 'cookies.jar');
  DeleteFile(App + 'core\settings.json');
  DeleteFile(App + 'core\cookies.jar');
  DeleteByMask(RemoveBackslash(App), 'steam_idle_*.json');
  DeleteByMask(RemoveBackslash(App), 'steam_idle_*.json.corrupt');
  DeleteDir(App + 'data');
  DeleteDir(App + 'giveaways_engine\data');
  DeleteDir(App + '.backup_state');
  { empty folders left behind; RemoveDir does nothing when something is still inside }
  RemoveDir(App + 'giveaways_engine');
  RemoveDir(App + 'core');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    { "No" is the default: keeping the sign-ins is the safe answer }
    if AskAboutData then
      DeleteUserData := MsgBox(CustomMessage('UninstallAskData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
    Log(Format('Uninstall: delete user data = %d', [Ord(DeleteUserData)]));
    RemoveOwnAutostart;
    RemoveOwnSchedulerTask;
    RemoveMaintenanceHelper;
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    if DeleteUserData then
      DeleteUserDataFiles;
  end;
end;
