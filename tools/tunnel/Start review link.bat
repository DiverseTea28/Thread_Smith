@echo off
rem Starts the clothing review page + Cloudflare tunnel in the background (no windows).
rem The link to open on your laptop is written to LINK.txt in this folder.
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','%~dp0review_link.ps1'"
echo Started. Wait about a minute, then open LINK.txt in this folder for the link.
timeout /t 5 >nul
