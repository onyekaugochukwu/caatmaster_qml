@echo off
rem Windows Task Scheduler: run the vendor payments workflow on this month's
rem files in a drop folder. Needs CaatMaster installed with "Add the
rem caatmaster command to my PATH" ticked (or use the full path below).
rem
rem Register it once, to run at 06:00 on the 3rd of every month:
rem   schtasks /Create /TN "CaatMaster\Vendor payments" /SC MONTHLY /D 3 /ST 06:00 ^
rem     /TR "\"%USERPROFILE%\CaatMaster\run_vendor_payments.cmd\""

setlocal
set CAATMASTER=caatmaster
if exist "%LOCALAPPDATA%\Programs\CaatMaster\caatmaster.com" set CAATMASTER="%LOCALAPPDATA%\Programs\CaatMaster\caatmaster.com"

set WORKFLOW=%USERPROFILE%\CaatMaster\vendor_payments.caatflow
set DROP=\\fileserver\finance\exports\payments
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM"') do set PERIOD=%%d
set OUT=%USERPROFILE%\CaatMaster\runs\%PERIOD%

%CAATMASTER% run "%WORKFLOW%" --input-dir "%DROP%" --out "%OUT%" --quiet
set CODE=%ERRORLEVEL%

if %CODE%==0 echo %date% %time% clean>> "%USERPROFILE%\CaatMaster\runs\history.log"
if %CODE%==1 echo %date% %time% FINDINGS - review %OUT%\report.html>> "%USERPROFILE%\CaatMaster\runs\history.log"
if %CODE%==2 echo %date% %time% FAILED - see %OUT%\run.json>> "%USERPROFILE%\CaatMaster\runs\history.log"
exit /b %CODE%
