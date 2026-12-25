@echo off
rem Builds bin\dlss5-probe.addon64 and bin\dlss5-probe.addon32 (MSVC, /O2, static CRT /MT).
setlocal
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
set "VS="
for /f "usebackq delims=" %%i in (`call "%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%i"
if not defined VS (echo vswhere found no MSVC & exit /b 1)
cd /d "%~dp0"
if not exist bin mkdir bin
call :one x64 64 || exit /b 1
call :one x86 32 || exit /b 1
del /q bin\*.obj bin\*.exp bin\*.lib bin\*.res 2>nul
echo built bin\dlss5-probe.addon64 and bin\dlss5-probe.addon32
exit /b 0

:one
setlocal
call "%VS%\VC\Auxiliary\Build\vcvarsall.bat" %1 >nul || exit /b 1
cd /d "%~dp0"
rc /nologo /fo bin\probe%2.res probe.rc || exit /b 1
cl /nologo /O2 /MT /EHsc /std:c++17 /W4 /GS /DUNICODE /D_UNICODE /I third_party\reshade\include /I third_party\imgui /I third_party\stb probe.cpp bin\probe%2.res /Fobin\probe%2.obj /Febin\dlss5-probe.addon%2 /link /DLL /OPT:REF /OPT:ICF || exit /b 1
endlocal
exit /b 0
