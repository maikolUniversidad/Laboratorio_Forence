"""
Punto de entrada principal — inicia la API con Uvicorn.
Uso: python -m app.main
"""

import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.api.main:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", 8000)),
        reload=os.getenv("DEV", "0") == "1",
        log_level="info",
    )
