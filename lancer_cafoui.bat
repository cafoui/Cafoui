@echo off
rem ======================================================================
rem  Lanceur de Cafoui pour Windows.
rem  Trouve QGIS (installateur OSGeo4W ou installateur autonome « QGIS 3.x »),
rem  prépare l'environnement (PATH, PYTHONPATH, QGIS_PREFIX_PATH) puis lance
rem  Cafoui. Usage : double-clic, ou « lancer_cafoui.bat --diagnostic ».
rem  Pour imposer une installation : définir OSGEO4W_ROOT avant de lancer.
rem ======================================================================
setlocal
chcp 65001 >nul
set "CAFOUI_DIR=%~dp0"
if "%CAFOUI_DIR:~-1%"=="\" set "CAFOUI_DIR=%CAFOUI_DIR:~0,-1%"

rem --- 1. Trouver QGIS ---------------------------------------------------
if defined OSGEO4W_ROOT if exist "%OSGEO4W_ROOT%\bin\o4w_env.bat" goto found
set "OSGEO4W_ROOT="
if exist "C:\OSGeo4W\bin\o4w_env.bat" (
    set "OSGEO4W_ROOT=C:\OSGeo4W"
    goto found
)
rem Installateur autonome : « C:\Program Files\QGIS 3.40.5 », etc. (la
rem dernière version trouvée l'emporte).
for /d %%D in ("%ProgramFiles%\QGIS 3*") do (
    if exist "%%~D\bin\o4w_env.bat" set "OSGEO4W_ROOT=%%~D"
)
if defined OSGEO4W_ROOT goto found

echo.
echo  QGIS est introuvable sur cet ordinateur.
echo  Installez QGIS 3.40 LTR ou plus récent (https://qgis.org), puis relancez.
echo  Si QGIS est installé ailleurs, définissez OSGEO4W_ROOT, par exemple :
echo      set OSGEO4W_ROOT=D:\OSGeo4W
echo.
pause
exit /b 1

:found
rem --- 2. Préparer l'environnement de QGIS ------------------------------
call "%OSGEO4W_ROOT%\bin\o4w_env.bat"
set "QGIS_DIR=qgis-ltr"
if not exist "%OSGEO4W_ROOT%\apps\qgis-ltr\bin" set "QGIS_DIR=qgis"
set "QGIS_HOME=%OSGEO4W_ROOT%\apps\%QGIS_DIR%"
set "QGIS_PREFIX_PATH=%QGIS_HOME%"
set "PATH=%QGIS_HOME%\bin;%PATH%"
set "PYTHONPATH=%QGIS_HOME%\python;%CAFOUI_DIR%;%PYTHONPATH%"
set "QT_PLUGIN_PATH=%QGIS_HOME%\qtplugins;%OSGEO4W_ROOT%\apps\Qt5\plugins;%OSGEO4W_ROOT%\apps\Qt6\plugins"

rem --- 3. Lancer Cafoui ---------------------------------------------------
echo Cafoui démarre (QGIS : %QGIS_HOME%)...
python -m cafoui %*
set "CODE=%ERRORLEVEL%"
rem En cas d'erreur (ou pour le diagnostic), on garde la fenêtre ouverte.
if not "%CODE%"=="0" pause
if /i "%~1"=="--diagnostic" if "%CODE%"=="0" pause
endlocal & exit /b %CODE%
