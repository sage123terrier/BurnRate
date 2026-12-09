#!/data/data/com.termux/files/usr/bin/bash
# Copied to ~/.termux/boot/ by install-boot: starts BurnRate whenever the phone boots (needs the Termux:Boot app).
termux-wake-lock
cd ~/BurnRate && . .venv/bin/activate && exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >> ~/burnrate.log 2>&1
