@echo off
cd /d "%~dp0"
docker run --rm -v "%cd%:/app" -w /app python:3.13-slim python page.py > log.txt 2>&1
