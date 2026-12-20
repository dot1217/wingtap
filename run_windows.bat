@echo off
chcp 65001 >nul
setlocal
title WingTap (윙탭) - 무료 AI 컴퓨터 조종사
cd /d "%~dp0"

echo ==============================================
echo   WingTap (윙탭) - 무료 AI 컴퓨터 조종사
echo ==============================================
echo.

rem --- 1) Python 3 확인 ---
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [오류] Python 3가 설치되어 있지 않아요.
  echo        https://www.python.org/downloads/ 에서 Python 3.10 이상을 설치하고
  echo        설치 첫 화면에서 "Add python.exe to PATH" 를 꼭 체크해 주세요.
  echo.
  pause
  exit /b 1
)

rem --- 2) 가상환경(.venv) 준비 ---
if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 가상환경(.venv)을 만드는 중...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo [오류] 가상환경을 만들지 못했어요. Python 설치를 확인해 주세요.
    pause
    exit /b 1
  )
)
set "PYEXE=.venv\Scripts\python.exe"

rem --- 3) 패키지 설치, 처음 한 번만 ---
echo [2/3] 필요한 패키지를 확인하는 중...
"%PYEXE%" -c "import pyautogui, mss, PIL, speech_recognition" >nul 2>nul
if errorlevel 1 (
  echo       처음 한 번만 설치해요. 1~3분쯤 걸려요...
  "%PYEXE%" -m pip install --upgrade pip >nul 2>nul
  "%PYEXE%" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo       일부 패키지를 설치하지 못해서 핵심 패키지만 다시 설치할게요...
    "%PYEXE%" -m pip install pyautogui mss Pillow SpeechRecognition
  )
)

rem --- 4) 실행 ---
echo [3/3] WingTap을 실행합니다!
echo.
"%PYEXE%" wingtap.py
if errorlevel 1 (
  echo.
  echo 앱이 오류로 종료됐어요. 위에 오류 메시지를 확인해 주세요.
  pause
)
endlocal
