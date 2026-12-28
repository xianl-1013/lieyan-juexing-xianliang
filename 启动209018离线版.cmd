@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "project_dir=%CD%"
if exist ".publish\repo\android-client\start_mumu.py" set "project_dir=%CD%\.publish\repo"
set "assets_dir=%CD%\MuMu-209018"
if not exist "%assets_dir%\gamecaches-209018.zip" if exist "%project_dir%\..\..\MuMu-209018\gamecaches-209018.zip" set "assets_dir=%project_dir%\..\..\MuMu-209018"
set "python_bin=python"
if exist ".venv\Scripts\python.exe" set "python_bin=%CD%\.venv\Scripts\python.exe"
if not exist ".venv\Scripts\python.exe" if exist "%project_dir%\..\..\.venv\Scripts\python.exe" set "python_bin=%project_dir%\..\..\.venv\Scripts\python.exe"
"%python_bin%" "%project_dir%\android-client\start_mumu.py" --native-assets "%assets_dir%" %*
set "result=%ERRORLEVEL%"
if not "%result%"=="0" pause
popd
exit /b %result%
