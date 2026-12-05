@echo off
rem Chrome starts this through cmd.exe; uv runs the host with its Python.
uv run --quiet --script "%~dp0host.py" %*
