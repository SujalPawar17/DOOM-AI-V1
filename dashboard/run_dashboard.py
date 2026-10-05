import os
import sys
import time
import threading
import webbrowser
import uvicorn

# Ensure project root directory is in sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from dashboard.server import app

def open_browser():
    time.sleep(1.2)
    url = "http://localhost:8000"
    print(f"\n[DOOM HUD] [LAUNCH] Opening Holographic Control Center at: {url}")
    try:
        webbrowser.open(url)
    except Exception as e:
        print(f"[DOOM HUD] Note: Open {url} in your browser ({e})")

if __name__ == "__main__":
    print("=" * 60)
    print("[DOOM V3] PERSONAL AI OPERATING SYSTEM DASHBOARD")
    print("=" * 60)
    print("[*] Starting FastAPI & WebSocket Telemetry Server on Port 8000...")
    
    # Launch browser in background thread
    threading.Thread(target=open_browser, daemon=True).start()
    
    # Start Uvicorn Server (V14.1: loopback unless DOOM_DASHBOARD_HOST + DOOM_ALLOW_NETWORK_BIND=1)
    from core.v14.http_boundary import bind_host
    uvicorn.run(app, host=bind_host("DOOM_DASHBOARD_HOST"), port=8000, log_level="info")
