"""Entry point for the FastAPI server.

    cd poc-chat-app/backend
    source .venv/bin/activate
    python main.py        # or: uvicorn main:app --port 8000 --reload
"""

from __future__ import annotations

import warnings

import uvicorn
from dotenv import load_dotenv

from server.app import create_app

load_dotenv()
warnings.filterwarnings("ignore", category=UserWarning, module="pydantic")

app = create_app()

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
