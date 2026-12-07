@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 安裝讀取 PDF 的套件（pypdf，免費，只需要安裝一次）...
python -m pip install --upgrade pypdf
echo.
if errorlevel 1 (echo 安裝失敗，請把畫面截圖給 Claude) else (echo 安裝完成！之後每月更新時就會讀取申請須知 PDF。)
pause
