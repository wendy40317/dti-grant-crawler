@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   政府補助爬蟲
echo ============================================
echo   1. 完整更新（全部來源，每月跑這個，約 10-15 分鐘）
echo   2. 只抓經濟部補助公告（約 3 分鐘）
echo   3. 只重新分類（不上網，幾秒鐘）
echo   4. 只抓其他機關來源（勞發署、數產署、能源署、國貿署、臺北市、地方SBIR）
echo   ------------------------------------------
echo   5. 產生網站審核頁面（跑完 1 之後）
echo   6. （備用）用 Excel 審核清單產生 grants_rules.json
echo ============================================
set /p choice=請輸入 1～6 後按 Enter：
echo.
if "%choice%"=="1" python crawler.py
if "%choice%"=="2" python crawler.py --only "補助資訊公告,業務消息,訊息公告"
if "%choice%"=="3" python crawler.py --export-only
if "%choice%"=="4" python crawler.py --only "勞發署,數產署,能源署,國貿署,臺北市,地方SBIR"
if "%choice%"=="5" python site_sync.py review
if "%choice%"=="6" python site_sync.py apply
echo.
echo ============================================
if "%choice%"=="5" (echo 審核頁面已用瀏覽器打開：勾選後按「產生網站檔案」，新的 grants_rules.json 會在「下載」資料夾) else if "%choice%"=="6" (echo 新的網站資料在「網站資料」資料夾的 grants_rules.json) else (echo 跑完了！報告在 report_今天日期.md，資料在 grants_crawled.json)
echo ============================================
pause
