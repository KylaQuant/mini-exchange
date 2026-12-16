FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY exchange ./exchange

ENV PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "uvicorn exchange.main:app --host 0.0.0.0 --port ${PORT}"]
