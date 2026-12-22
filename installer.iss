; =======================================================
;   JARVIS - Script d'installation permanent Inno Setup
;   Cible : Windows 10 / 11 (x64 / ARM64 compatible x64)
;   Editeur : Tommy579
; =======================================================

#ifndef MyAppVersion
  #define MyAppVersion "2.1.0"
#endif

[Setup]
AppId={{A35B916F-272A-4F35-983C-B97419C152F9}
AppName=JARVIS
AppVersion={#MyAppVersion}
AppVerName=JARVIS {#MyAppVersion}
AppPublisher=Tommy579
AppPublisherURL=https://github.com/Tommy579/jarvis
AppSupportURL=https://github.com/Tommy579/jarvis/issues
AppUpdatesURL=https://github.com/Tommy579/jarvis/releases
DefaultDirName={autopf}\JARVIS
DefaultGroupName=JARVIS
DisableDirPage=no
DisableProgramGroupPage=auto
AllowNoIcons=yes
OutputDir=dist\installer
OutputBaseFilename=JARVIS-Setup-{#MyAppVersion}
SetupIconFile=jarvis_icon.ico
UninstallDisplayIcon={app}\jarvis_icon.ico
UninstallDisplayName=JARVIS {#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le &Bureau"; GroupDescription: "Raccourcis et intégration Windows :"; Flags: checkedonce
Name: "autostart"; Description: "Lancer JARVIS automatiquement au démarrage de &Windows"; GroupDescription: "Raccourcis et intégration Windows :"; Flags: unchecked

[Files]
Source: "dist\JARVIS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\JARVIS"; Filename: "{app}\jarvis.exe"; IconFilename: "{app}\jarvis_icon.ico"
Name: "{group}\JARVIS (Mode diagnostic)"; Filename: "{app}\JARVIS-debug.cmd"; IconFilename: "{app}\jarvis_icon.ico"
Name: "{group}\Désinstaller JARVIS"; Filename: "{uninstallexe}"
Name: "{autodesktop}\JARVIS"; Filename: "{app}\jarvis.exe"; IconFilename: "{app}\jarvis_icon.ico"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "JARVIS"; ValueData: """{app}\jarvis.exe"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\jarvis.exe"; Description: "Lancer JARVIS maintenant"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
var
  ApiKeyPage: TWizardPage;
  OpenRouterEdit: TEdit;
  GeminiEdit: TEdit;
  FreeLlmEdit: TEdit;
  OllamaEdit: TEdit;
  ShowKeysCheck: TNewCheckBox;
  ApiKeysPrefilled: Boolean;

procedure ShowKeysCheckClick(Sender: TObject);
var
  MaskChar: Char;
begin
  if ShowKeysCheck.Checked then
    MaskChar := #0
  else
    MaskChar := '*';
  OpenRouterEdit.PasswordChar := MaskChar;
  GeminiEdit.PasswordChar := MaskChar;
  FreeLlmEdit.PasswordChar := MaskChar;
end;

function IsValidApiValue(const Value: String): Boolean;
var
  Cleaned: String;
begin
  Cleaned := Trim(Value);
  Result :=
    (Cleaned <> '') and
    (CompareText(Cleaned, 'votre_cle_openrouter_ici') <> 0) and
    (CompareText(Cleaned, 'votre_cle_gemini_ici') <> 0);
end;

function StripLeadingBom(const Line: String): String;
begin
  Result := Line;
  if (Length(Result) >= 1) and (Ord(Result[1]) = 65279) then
    Delete(Result, 1, 1)
  else if (Length(Result) >= 3) and (Ord(Result[1]) = 239) and (Ord(Result[2]) = 187) and (Ord(Result[3]) = 191) then
    Delete(Result, 1, 3);
end;

function StripQuotes(const Value: String): String;
var
  Len: Integer;
begin
  Result := Trim(Value);
  Len := Length(Result);
  if Len >= 2 then
  begin
    if ((Result[1] = '"') and (Result[Len] = '"')) or ((Result[1] = '''') and (Result[Len] = '''')) then
      Result := Trim(Copy(Result, 2, Len - 2));
  end;
end;

function ReadEnvKeyFromFile(const FilePath, Key: String): String;
var
  Lines: TArrayOfString;
  I: Integer;
  Line: String;
  Prefix: String;
begin
  Result := '';
  if not FileExists(FilePath) then
    Exit;
  if not LoadStringsFromFile(FilePath, Lines) then
    Exit;
  Prefix := Key + '=';
  for I := 0 to GetArrayLength(Lines) - 1 do
  begin
    Line := Lines[I];
    if I = 0 then
      Line := StripLeadingBom(Line);
    Line := Trim(Line);
    if Copy(Line, 1, Length(Prefix)) = Prefix then
    begin
      Result := StripQuotes(Copy(Line, Length(Prefix) + 1, Length(Line)));
      Exit;
    end;
  end;
end;

procedure PrefillEditIfEmpty(Edit: TEdit; const Key, AppEnvPath, UserEnvPath: String);
var
  Val: String;
begin
  if Trim(Edit.Text) <> '' then
    Exit;
  Val := ReadEnvKeyFromFile(UserEnvPath, Key);
  if not IsValidApiValue(Val) then
    Val := ReadEnvKeyFromFile(AppEnvPath, Key);
  if IsValidApiValue(Val) then
    Edit.Text := Val;
end;

procedure InitializeWizard;
var
  W: Integer;
  LabelText: TNewStaticText;
  OpenRouterLabel: TNewStaticText;
  GeminiLabel: TNewStaticText;
  FreeLlmLabel: TNewStaticText;
  OllamaLabel: TNewStaticText;
begin
  ApiKeysPrefilled := False;
  ApiKeyPage := CreateCustomPage(
    wpSelectDir,
    'Configuration des clés API principales',
    'Renseignez au moins une clé API principale pour activer JARVIS.'
  );
  W := ApiKeyPage.SurfaceWidth;

  LabelText := TNewStaticText.Create(ApiKeyPage);
  LabelText.Parent := ApiKeyPage.Surface;
  LabelText.Caption := 'Renseignez au moins une clé API (OpenRouter, Console Cloud, FreeLLM API) ou une URL Ollama locale :';
  LabelText.Left := ScaleX(0);
  LabelText.Top := ScaleY(0);
  LabelText.Width := W;
  LabelText.Height := ScaleY(28);
  LabelText.WordWrap := True;

  OpenRouterLabel := TNewStaticText.Create(ApiKeyPage);
  OpenRouterLabel.Parent := ApiKeyPage.Surface;
  OpenRouterLabel.Caption := 'Clé API OpenRouter (OPENROUTER_API_KEY) :';
  OpenRouterLabel.Left := ScaleX(0);
  OpenRouterLabel.Top := ScaleY(34);
  OpenRouterLabel.Width := W;
  OpenRouterLabel.Height := ScaleY(15);

  OpenRouterEdit := TEdit.Create(ApiKeyPage);
  OpenRouterEdit.Parent := ApiKeyPage.Surface;
  OpenRouterEdit.Left := ScaleX(0);
  OpenRouterEdit.Top := ScaleY(50);
  OpenRouterEdit.Width := W;
  OpenRouterEdit.Height := ScaleY(21);
  OpenRouterEdit.PasswordChar := '*';

  GeminiLabel := TNewStaticText.Create(ApiKeyPage);
  GeminiLabel.Parent := ApiKeyPage.Surface;
  GeminiLabel.Caption := 'Clé API Console Cloud / Gemini (GEMINI_API_KEY) :';
  GeminiLabel.Left := ScaleX(0);
  GeminiLabel.Top := ScaleY(78);
  GeminiLabel.Width := W;
  GeminiLabel.Height := ScaleY(15);

  GeminiEdit := TEdit.Create(ApiKeyPage);
  GeminiEdit.Parent := ApiKeyPage.Surface;
  GeminiEdit.Left := ScaleX(0);
  GeminiEdit.Top := ScaleY(94);
  GeminiEdit.Width := W;
  GeminiEdit.Height := ScaleY(21);
  GeminiEdit.PasswordChar := '*';

  FreeLlmLabel := TNewStaticText.Create(ApiKeyPage);
  FreeLlmLabel.Parent := ApiKeyPage.Surface;
  FreeLlmLabel.Caption := 'Clé API FreeLLM API (FREELLM_API_KEY) :';
  FreeLlmLabel.Left := ScaleX(0);
  FreeLlmLabel.Top := ScaleY(122);
  FreeLlmLabel.Width := W;
  FreeLlmLabel.Height := ScaleY(15);

  FreeLlmEdit := TEdit.Create(ApiKeyPage);
  FreeLlmEdit.Parent := ApiKeyPage.Surface;
  FreeLlmEdit.Left := ScaleX(0);
  FreeLlmEdit.Top := ScaleY(138);
  FreeLlmEdit.Width := W;
  FreeLlmEdit.Height := ScaleY(21);
  FreeLlmEdit.PasswordChar := '*';

  OllamaLabel := TNewStaticText.Create(ApiKeyPage);
  OllamaLabel.Parent := ApiKeyPage.Surface;
  OllamaLabel.Caption := 'URL Ollama local (optionnel, ex. http://127.0.0.1:11434/v1) :';
  OllamaLabel.Left := ScaleX(0);
  OllamaLabel.Top := ScaleY(166);
  OllamaLabel.Width := W;
  OllamaLabel.Height := ScaleY(15);

  OllamaEdit := TEdit.Create(ApiKeyPage);
  OllamaEdit.Parent := ApiKeyPage.Surface;
  OllamaEdit.Left := ScaleX(0);
  OllamaEdit.Top := ScaleY(182);
  OllamaEdit.Width := W;
  OllamaEdit.Height := ScaleY(21);

  ShowKeysCheck := TNewCheckBox.Create(ApiKeyPage);
  ShowKeysCheck.Parent := ApiKeyPage.Surface;
  ShowKeysCheck.Caption := 'Afficher les clés saisies';
  ShowKeysCheck.Left := ScaleX(0);
  ShowKeysCheck.Top := ScaleY(210);
  ShowKeysCheck.Width := W;
  ShowKeysCheck.Height := ScaleY(17);
  ShowKeysCheck.OnClick := @ShowKeysCheckClick;
end;

procedure CurPageChanged(CurPageID: Integer);
var
  AppEnvPath: String;
  UserEnvPath: String;
begin
  if (CurPageID = ApiKeyPage.ID) and (not ApiKeysPrefilled) then
  begin
    ApiKeysPrefilled := True;
    // Utiliser WizardDirValue ici car {app} n'est pas resolu avant ssInstall.
    AppEnvPath := AddBackslash(WizardDirValue) + '.env';
    UserEnvPath := ExpandConstant('{userappdata}\JARVIS\.env');
    PrefillEditIfEmpty(OpenRouterEdit, 'OPENROUTER_API_KEY', AppEnvPath, UserEnvPath);
    PrefillEditIfEmpty(GeminiEdit, 'GEMINI_API_KEY', AppEnvPath, UserEnvPath);
    PrefillEditIfEmpty(FreeLlmEdit, 'FREELLM_API_KEY', AppEnvPath, UserEnvPath);
    PrefillEditIfEmpty(OllamaEdit, 'OLLAMA_BASE_URL', AppEnvPath, UserEnvPath);
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = ApiKeyPage.ID then
  begin
    if (not IsValidApiValue(OpenRouterEdit.Text)) and
       (not IsValidApiValue(GeminiEdit.Text)) and
       (not IsValidApiValue(FreeLlmEdit.Text)) and
       (not IsValidApiValue(OllamaEdit.Text)) then
    begin
      MsgBox(
        'Veuillez renseigner au moins une clé API principale (OpenRouter, Console Cloud, FreeLLM API) ou une URL Ollama pour continuer l''installation.',
        mbError,
        MB_OK
      );
      Result := False;
    end;
  end;
end;

procedure UpsertEnvKey(var Lines: TArrayOfString; const Key, Value: String);
var
  I: Integer;
  Len: Integer;
  Prefix: String;
  Line: String;
  Cleaned: String;
begin
  if not IsValidApiValue(Value) then
    Exit;
  Cleaned := Trim(Value);
  Prefix := Key + '=';
  for I := 0 to GetArrayLength(Lines) - 1 do
  begin
    Line := Lines[I];
    if I = 0 then
      Line := StripLeadingBom(Line);
    if Copy(Trim(Line), 1, Length(Prefix)) = Prefix then
    begin
      Lines[I] := Prefix + Cleaned;
      Exit;
    end;
  end;
  Len := GetArrayLength(Lines);
  SetArrayLength(Lines, Len + 1);
  Lines[Len] := Prefix + Cleaned;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  EnvPath: String;
  Lines: TArrayOfString;
begin
  if CurStep = ssPostInstall then
  begin
    EnvPath := ExpandConstant('{app}\.env');
    if (not FileExists(EnvPath)) or (not LoadStringsFromFile(EnvPath, Lines)) then
    begin
      SetArrayLength(Lines, 1);
      Lines[0] := '# JARVIS Configuration - Genere par l''installateur Windows';
    end
    else if GetArrayLength(Lines) > 0 then
      Lines[0] := StripLeadingBom(Lines[0]);

    UpsertEnvKey(Lines, 'OPENROUTER_API_KEY', OpenRouterEdit.Text);
    UpsertEnvKey(Lines, 'GEMINI_API_KEY', GeminiEdit.Text);
    UpsertEnvKey(Lines, 'FREELLM_API_KEY', FreeLlmEdit.Text);
    UpsertEnvKey(Lines, 'OLLAMA_BASE_URL', OllamaEdit.Text);

    SaveStringsToUTF8FileWithoutBOM(EnvPath, Lines, False);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if SuppressibleMsgBox(
      'Souhaitez-vous également supprimer les données, configurations et bases de données locales de JARVIS (%APPDATA%\JARVIS) ?',
      mbConfirmation,
      MB_YESNO,
      IDNO
    ) = IDYES then
    begin
      DelTree(ExpandConstant('{userappdata}\JARVIS'), True, True, True);
      DeleteFile(ExpandConstant('{app}\.env'));
      DelTree(ExpandConstant('{app}\jarvis-data'), True, True, True);
      DelTree(ExpandConstant('{app}\browser-profile'), True, True, True);
      DeleteFile(ExpandConstant('{app}\jarvis.log'));
    end;
  end;
end;
