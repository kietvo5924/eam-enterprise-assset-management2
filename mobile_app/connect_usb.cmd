@echo off
rem Chuyển tiếp cổng 8000 và 9900 qua USB để điện thoại truy cập dịch vụ trên máy tính.
setlocal
set "ADB=adb.exe"
if exist "%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe" set "ADB=%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
if exist "%ANDROID_HOME%\platform-tools\adb.exe" set "ADB=%ANDROID_HOME%\platform-tools\adb.exe"
if exist "%ANDROID_SDK_ROOT%\platform-tools\adb.exe" set "ADB=%ANDROID_SDK_ROOT%\platform-tools\adb.exe"
for %%P in (8000 9900) do (
    "%ADB%" reverse tcp:%%P tcp:%%P || exit /b 1
)
"%ADB%" reverse --list
