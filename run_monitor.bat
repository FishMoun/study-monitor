@echo off
REM 在工作区根目录运行；使用独立虚拟环境，不影响系统 Python
.venv-mp\Scripts\python.exe -m study_monitor.app %*
