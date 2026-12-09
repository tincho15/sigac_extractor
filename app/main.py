import logging

from fastapi import FastAPI

from app.presentation.routes.extracciones import router as extracciones_router
from app.presentation.routes.health import router as health_router

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

app = FastAPI(title="SIGAC Extractor")
app.include_router(health_router)
app.include_router(extracciones_router)
