@echo off
title Market Analyzer - Cafe & Crypto
color 0A
echo.
echo  ====================================================
echo   Market Analyzer - Cafe Conilon 7/8 + Crypto
echo  ====================================================
echo.

cd /d "D:\Claw\cafe_analyzer"

echo  Verificando dependencias...
pip install flask anthropic requests beautifulsoup4 lxml python-dotenv apscheduler "numpy<3" "pandas>=2.2" ta -q --disable-pip-version-check
echo  Dependencias OK!
echo.
echo  Servidor iniciando...
echo  ====================================================
echo   Acesse no navegador: http://localhost:5001
echo  ====================================================
echo.
echo  NAO FECHE ESTA JANELA enquanto usar o sistema!
echo  Para parar: pressione CTRL+C
echo.

python app.py

echo.
echo  Servidor encerrado.
pause
