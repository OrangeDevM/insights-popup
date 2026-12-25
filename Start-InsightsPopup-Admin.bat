@echo off
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Start-Process -FilePath '%~dp0InsightsPopup.exe' -ArgumentList '--replace' -WorkingDirectory '%~dp0' -Verb RunAs"
