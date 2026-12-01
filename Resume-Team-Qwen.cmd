@echo off
setlocal EnableExtensions
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "TEAM_PROGRAM=api\run_team.py"
set "TEAM_ARGS="
if /I "%~1"=="--status" (
    set "TEAM_PROGRAM=api\report_full.py"
    goto find_python
)
if /I "%~1"=="--verify-only" (
    set "TEAM_ARGS=--verify-only"
    goto find_python
)
if not "%~1"=="" (
    echo Usage: Resume-Team-Qwen.cmd [--status ^| --verify-only]
    exit /b 2
)

:find_python
set "TEAM_PYTHON="
if /I "%CONDA_DEFAULT_ENV%"=="qwen3.5" if exist "%CONDA_PREFIX%\python.exe" set "TEAM_PYTHON=%CONDA_PREFIX%\python.exe"
if not defined TEAM_PYTHON if defined CONDA_EXE for %%I in ("%CONDA_EXE%") do if exist "%%~dpI..\envs\qwen3.5\python.exe" set "TEAM_PYTHON=%%~dpI..\envs\qwen3.5\python.exe"
if not defined TEAM_PYTHON if exist "E:\Anaconda\envs\qwen3.5\python.exe" set "TEAM_PYTHON=E:\Anaconda\envs\qwen3.5\python.exe"
if defined TEAM_PYTHON goto run
where conda >nul 2>nul
if errorlevel 1 (
    echo Cannot locate qwen3.5. Open Anaconda Prompt and run this file there.
    exit /b 1
)
call conda run --no-capture-output -n qwen3.5 python -u "%TEAM_PROGRAM%" %TEAM_ARGS%
goto finish

:run
"%TEAM_PYTHON%" -u "%TEAM_PROGRAM%" %TEAM_ARGS%

:finish
set "TEAM_RESULT=%ERRORLEVEL%"
popd
exit /b %TEAM_RESULT%
