@echo off
title Market Analyzer
cd /d "D:\Claw\cafe_analyzer"
echo Instalando dependencias...
pip install flask anthropic requests beautifulsoup4 lxml python-dotenv apscheduler "numpy<3" "pandas>=2.2" ta -q --disable-pip-version-check
echo.
echo ===================================
echo  Acesse: http://localhost:5001
echo  NAO feche esta janela!
echo ===================================
echo.
python app.py
pause
