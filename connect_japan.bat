@echo off
net session >nul 2>&1
if %errorLevel% == 0 (
    python "%~dp0vpn.py" connect
    pause
) else (
    powershell -Command "Start-Process cmd -ArgumentList '/k cd /d ""%~dp0"" && python vpn.py connect && pause' -Verb RunAs"
)
