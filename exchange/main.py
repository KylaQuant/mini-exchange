"""Entry point: uvicorn exchange.main:app"""
from .api import create_app

app = create_app()
