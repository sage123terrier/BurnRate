#!/data/data/com.termux/files/usr/bin/bash
# Start BurnRate on an Android phone (Termux). Reachable from this phone and your Tailscale devices only.
cd "$(dirname "$0")/.." || exit 1
termux-wake-lock 2>/dev/null   # keep running with the screen off
if [ ! -d .venv ]; then
  echo "First run: setting up Python (this can take 5-10 minutes once)..."
  python -m venv --system-site-packages .venv || exit 1
  . .venv/bin/activate
  pip install -r requirements.txt || exit 1
else
  . .venv/bin/activate
fi
[ -f .env ] || python scripts/setup.py || exit 1
echo "BurnRate: on this phone open http://127.0.0.1:8000"
TSIP=$(ip -4 addr show tun0 2>/dev/null | grep -o '100\.[0-9.]*' | head -1)
[ -n "$TSIP" ] && echo "From your laptop open http://$TSIP:8000 (Tailscale must be on)"
exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
