import uvicorn
import logging
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from drishti.api import app

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("drishti.app")

# Resolve static directory
static_dir = Path(__file__).resolve().parent / "static"
if not static_dir.exists():
    static_dir.mkdir(parents=True, exist_ok=True)
    logger.info(f"Created static files directory at: {static_dir}")

# Mount static files at root
app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

if __name__ == "__main__":
    logger.info("Starting DRISHTI Web Application Server on http://127.0.0.1:8000")
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
