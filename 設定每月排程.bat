@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 設定 Windows 工作排程：每月 1 日 10:00 自動更新（沒開機的話，下次開機時補跑）
schtasks /create /tn "DTI-grant-monthly" /tr "\"%~dp0monthly_update.bat\"" /sc monthly /d 1 /st 10:00 /f
powershell -NoProfile -Command "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2); Set-ScheduledTask -TaskName 'DTI-grant-monthly' -Settings $s | Out-Null"
echo.
if errorlevel 1 (echo 設定失敗，請把畫面截圖給 Claude) else (echo 設定完成！可以在「工作排程器」裡看到 DTI-grant-monthly)
pause
