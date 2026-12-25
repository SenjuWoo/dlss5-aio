@echo off
rem For scripts and PowerShell: waits for DLSS5-AIO.exe, passes on what it prints and ends with its exit code.
"%~dp0DLSS5-AIO.exe" %*
exit /b %errorlevel%
