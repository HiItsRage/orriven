; Inno Setup script for building the standalone Windows installer for Orriven.
; Invoke via:
;   iscc /DMyAppVersion=0.1.0 /DSourceDir="dist\orriven" /DOutputDir="dist" scripts\orriven.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\orriven"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{8E9E472D-98C4-4F0F-9D5E-8B3B8D1E2F41}
AppName=Orriven
AppVersion={#MyAppVersion}
AppPublisher=HiItsRage
AppPublisherURL=https://github.com/HiItsRage/orriven
AppSupportURL=https://github.com/HiItsRage/orriven/issues
AppUpdatesURL=https://github.com/HiItsRage/orriven/releases
DefaultDirName={localappdata}\Programs\Orriven
DefaultGroupName=Orriven
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesEnvironment=yes
OutputDir={#OutputDir}
OutputBaseFilename=orriven-v{#MyAppVersion}-windows-x86_64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: "addtopath"; Description: "Add Orriven to PATH"; GroupDescription: "Additional tasks:"; Flags: checkedonce

[Code]
procedure AddToUserPath(DirToAdd: string);
var
  CurrentPath: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', CurrentPath) then
    CurrentPath := '';
  if Pos(';' + UpperCase(DirToAdd) + ';', ';' + UpperCase(CurrentPath) + ';') > 0 then
    exit;
  if (CurrentPath <> '') and (CurrentPath[Length(CurrentPath)] <> ';') then
    CurrentPath := CurrentPath + ';';
  CurrentPath := CurrentPath + DirToAdd;
  RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', CurrentPath);
end;

procedure RemoveFromUserPath(DirToRemove: string);
var
  CurrentPath, UpperPath, Target, NewPath: string;
  Idx: Integer;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', CurrentPath) then
    exit;
  UpperPath := ';' + UpperCase(CurrentPath) + ';';
  Target := ';' + UpperCase(DirToRemove) + ';';
  Idx := Pos(Target, UpperPath);
  if Idx = 0 then
    exit;
  NewPath := CurrentPath;
  Delete(NewPath, Idx, Length(DirToRemove) + 1);
  if (Length(NewPath) > 0) and (NewPath[1] = ';') then
    Delete(NewPath, 1, 1);
  if (Length(NewPath) > 0) and (NewPath[Length(NewPath)] = ';') then
    Delete(NewPath, Length(NewPath), 1);
  RegWriteExpandStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', NewPath);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddToUserPath(ExpandConstant('{app}'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveFromUserPath(ExpandConstant('{app}'));
end;
