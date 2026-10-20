FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY sentinel ./sentinel
COPY dashboard.py ./dashboard.py
COPY assets ./assets
RUN pip install --no-cache-dir .
EXPOSE 8000 8501
CMD ["uvicorn", "sentinel.api:app", "--host", "0.0.0.0", "--port", "8000"]
