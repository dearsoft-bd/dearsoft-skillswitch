@echo off
setlocal
set "ENGINE=%~dp0.."
"%ENGINE%\win-python\python.exe" -m hub.cli %*
exit /b %ERRORLEVEL%
