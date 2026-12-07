@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 上傳最新的網站檔案到 GitHub...
git add -A
git commit -m "更新網站"
git pull --no-edit
git push
echo.
echo 完成！約 1～2 分鐘後網站會更新。
pause
