@echo off
rem Stops the background review page and Cloudflare tunnel started by "Start review link.bat".
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'powershell.exe' -and $_.CommandLine -match 'review_link.ps1') -or ($_.Name -eq 'python.exe' -and $_.CommandLine -match 'review_clothing') -or $_.Name -eq 'cloudflared.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Stopped the review link.
timeout /t 3 >nul
