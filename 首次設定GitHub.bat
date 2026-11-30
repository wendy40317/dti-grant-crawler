@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   第一次設定：把這個資料夾連到 GitHub
echo ============================================
where git >nul 2>&1
if errorlevel 1 (
  echo 找不到 Git，請先安裝 Git for Windows 再執行這個檔案。
  pause
  exit /b
)
if exist .git (
  echo 這個資料夾已經設定過了，不用再執行。
  pause
  exit /b
)
set PYTHONUTF8=1
git init -b main
git config user.name "wendy40317"
git config user.email "wendy40317@users.noreply.github.com"
git config core.quotepath false
git remote add origin https://github.com/wendy40317/dti-grant-crawler.git
echo.
echo 下載 GitHub 上的資料...（如果跳出 GitHub 登入視窗，請登入）
git fetch origin
if errorlevel 1 (
  echo 下載失敗，請確認網路，或把畫面截圖給 Claude。
  pause
  exit /b
)
git reset --mixed origin/main
git checkout origin/main -- .github 報告 docs
if not exist 報告 mkdir 報告
move /y report_*.md 報告\ >nul 2>&1
move /y 審核清單_* 報告\ >nul 2>&1
python build_public.py
git add -A
git commit -m "改由電腦執行爬蟲"
git push -u origin main
echo.
echo ============================================
if errorlevel 1 (echo 上傳失敗，請把畫面截圖給 Claude) else (echo 設定完成！)
echo ============================================
pause
