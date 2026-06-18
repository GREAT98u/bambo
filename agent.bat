@echo off
:: agent.bat — Run the local coding agent from any directory.
:: 
:: Usage: agent              (works on the current folder)
::        agent -w C:\myapp  (works on a specific folder)
::
:: Setup: Add the folder containing this file to your Windows PATH.
::        Then just type "agent" from any project folder.

python "%~dp0main.py" %*
