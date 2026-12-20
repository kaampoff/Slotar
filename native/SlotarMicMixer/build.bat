@echo off
setlocal
set "HERE=%~dp0"
set "ROOT=%~dp0..\.."
set "OUTDIR=%ROOT%\src\resources"
set "OUT=%OUTDIR%\SlotarMicMixer.dll"

where cl >nul 2>nul
if errorlevel 1 (
  echo Не найден MSVC cl.exe.
  echo Запустите этот файл из "x64 Native Tools Command Prompt for VS 2022".
  echo Либо соберите CMake: cmake -S native\SlotarMicMixer -B native\SlotarMicMixer\build -A x64
  echo                    cmake --build native\SlotarMicMixer\build --config Release
  exit /b 1
)
if not exist "%OUTDIR%" mkdir "%OUTDIR%"
if not exist "%HERE%build" mkdir "%HERE%build"
pushd "%HERE%build"
cl /nologo /std:c++20 /O2 /EHsc /LD "%HERE%SlotarMicMixer.cpp" /Fe:"%OUT%" /Fo"%HERE%build\SlotarMicMixer.obj"
if errorlevel 1 (
  popd
  exit /b 1
)
popd
echo Готово: %OUT%
