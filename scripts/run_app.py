"""Run the Flask dev server:  python scripts/run_app.py   (http://127.0.0.1:5000)"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("FEDAPP_INSECURE_COOKIES", "1")   # local http only; production serves behind TLS
from app import create_app

if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
