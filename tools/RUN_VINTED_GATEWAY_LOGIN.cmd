@echo off
setlocal
title FADEWELL Gateway v2 - logowanie Vinted (figurophobia/vinted-mcp)
rem Login exactly as upstream (vinted login --wizard): a separate, independent session.
rem Started by the HQ button "Zaloguj ponownie do Vinted" (fadewell-login://...),
rem or once by double-click to install the button handler. Sends no cookie on its own:
rem only tools\vinted_gateway_relogin.py posts the new session to HQ with a one-time ticket.
set "SHA=8dd96238c67c134cfd0fe96305264089b00b62ed"
set "VENV=%LOCALAPPDATA%\fadewell-vinted-mcp"
set "HERE=%~dp0"
set "PY=py -3"
where py >nul 2>nul || set "PY=python"

rem Button handler for this Windows user only (no admin rights needed).
reg add "HKCU\Software\Classes\fadewell-login" /ve /d "URL:FADEWELL Vinted login" /f >nul
reg add "HKCU\Software\Classes\fadewell-login" /v "URL Protocol" /d "" /f >nul
reg add "HKCU\Software\Classes\fadewell-login\shell\open\command" /ve /d "\"%ComSpec%\" /c \"\"%~f0\" \"%%1\"\"" /f >nul

echo.
echo [1/2] Przypieta wersja vinted-mcp %SHA:~0,7% (instalacja tylko za pierwszym razem)...
if not exist "%VENV%\Scripts\python.exe" %PY% -m venv "%VENV%" || goto :fail
"%VENV%\Scripts\python.exe" -c "import vinted_mcp, playwright" 2>nul || (
  "%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q "vinted-mcp[browser] @ https://github.com/figurophobia/vinted-mcp/archive/%SHA%.zip" || "%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q "vinted-mcp[browser] @ git+https://github.com/figurophobia/vinted-mcp@%SHA%" || goto :fail
)

if "%~1"=="" (
  echo.
  echo Gotowe. Przycisk "Zaloguj ponownie do Vinted" w HQ ^(Vinted Center^) dziala na tym komputerze.
  echo Logowanie uruchamiaj odtad tylko z HQ.
  pause
  exit /b 0
)

echo.
echo [2/2] Logowanie do Vinted i przekazanie sesji do HQ...
"%VENV%\Scripts\python.exe" "%HERE%tools\vinted_gateway_relogin.py" "%~1" || goto :fail
pause
exit /b 0

:fail
echo.
echo BLAD - sesja nie zostala przekazana. Zrob zrzut tego okna i wklej do czatu (bez cookies).
pause
exit /b 1
