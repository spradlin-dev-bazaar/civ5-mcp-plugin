@echo off
rem Builds src\out\McpReloadCheck.dll, the do-nothing plugin that run.py adds to the test copy of the mod. Give the
rem folder of the Bazaar SDK that the MCP plugin builds with, as in build.cmd "C:\Bazaar 0.6 SDK".
setlocal
if "%~1"=="" (echo Give the Bazaar SDK's folder, as in build.cmd "C:\Bazaar 0.6 SDK". & exit /b 1)
if not exist "%~1\CivPlugin.vsprops" (echo "%~1" is not a Bazaar SDK: it has no CivPlugin.vsprops. & exit /b 1)
if not exist "%VS90COMNTOOLS%vsvars32.bat" (echo Visual C++ 2008 was not found. & exit /b 1)
call "%VS90COMNTOOLS%vsvars32.bat" >nul
set "BAZAAR_SDK=%~1"
vcbuild /nologo "%~dp0src\McpReloadCheck.vcproj" "Release|Win32"
endlocal & exit /b %ERRORLEVEL%
