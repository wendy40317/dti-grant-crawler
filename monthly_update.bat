@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
echo 正在更新政府補助資料，約 15 分鐘，跑完視窗會自動關閉...
echo ===== %date% %time% 開始 ===== >> update_log.txt
git pull --no-edit >> update_log.txt 2>&1
python crawler.py --no-save-html >> update_log.txt 2>&1
python site_sync.py review --no-open >> update_log.txt 2>&1
python build_public.py >> update_log.txt 2>&1
python matcher_sync.py >> update_log.txt 2>&1
if not exist 報告 mkdir 報告
move /y report_*.md 報告\ >nul 2>&1
move /y 審核清單_* 報告\ >nul 2>&1
git add -A >> update_log.txt 2>&1
git commit -m "每月更新 %date%" >> update_log.txt 2>&1
git push >> update_log.txt 2>&1
echo ===== %date% %time% 結束 ===== >> update_log.txt
