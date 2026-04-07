@echo off
title Configurar Tarefa Agendada - Market Analyzer
echo.
echo  Configurando execucao automatica diaria (Seg-Sex 09:00)...
echo.

set SCRIPT_DIR=%~dp0
set TASK_NAME=MarketAnalyzer_DailyRun

:: Remover tarefa antiga se existir
schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1

:: Criar nova tarefa - inicia o servidor e ele mesmo agenda a analise internamente
schtasks /create ^
  /tn "%TASK_NAME%" ^
  /tr "\"%SCRIPT_DIR%run.bat\"" ^
  /sc weekly ^
  /d MON,TUE,WED,THU,FRI ^
  /st 08:55 ^
  /rl HIGHEST ^
  /f

if errorlevel 1 (
    echo  [ERRO] Nao foi possivel criar a tarefa agendada.
    echo  Tente executar este arquivo como Administrador.
) else (
    echo  [OK] Tarefa agendada criada com sucesso!
    echo  Nome: %TASK_NAME%
    echo  Horario: Segunda a Sexta as 08:55 (inicia o servidor para a analise das 09:00)
    echo.
    echo  Para verificar: Abra "Agendador de Tarefas" no Windows
)

echo.
pause
