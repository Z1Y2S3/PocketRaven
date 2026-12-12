Unicode true
!ifndef RAVEN_OUTPUT_DIR
  !define RAVEN_OUTPUT_DIR "..\artifacts"
!endif
Name "口袋渡鸦 0.4.5 测试版"
OutFile "${RAVEN_OUTPUT_DIR}\PocketRaven-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\PocketRaven"
RequestExecutionLevel user
Icon "..\desktop\icons\icon.ico"
ShowInstDetails show
!include "MUI2.nsh"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Section
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r "${RAVEN_OUTPUT_DIR}\PocketRavenHost\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\口袋渡鸦.lnk" "$INSTDIR\PocketRaven.exe"
  CreateShortcut "$DESKTOP\口袋渡鸦.lnk" "$INSTDIR\PocketRaven.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\PocketRaven" "DisplayName" "口袋渡鸦"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\PocketRaven" "DisplayVersion" "0.4.5"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\PocketRaven" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd
Section "Uninstall"
  SetShellVarContext current
  Delete "$SMPROGRAMS\口袋渡鸦.lnk"
  Delete "$DESKTOP\口袋渡鸦.lnk"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\PocketRaven"
  !include "${RAVEN_OUTPUT_DIR}\uninstall.nsh"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
