FROM python:3.11-slim

WORKDIR /app

# Install deps first for better layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App code (the .dockerignore keeps .venv / caches / e2e artifacts out).
COPY chatbi_demo_agent ./chatbi_demo_agent
COPY data_agent ./data_agent

EXPOSE 8000

# Config is supplied at runtime via env (see docker-compose.yml / .env).
CMD ["uvicorn", "chatbi_demo_agent.server:app", "--host", "0.0.0.0", "--port", "8000"]
