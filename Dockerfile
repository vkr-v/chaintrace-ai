# ChainTrace AI - single-container prototype image.
# Runs the dependency-free stdlib server by default, so the image builds even
# with no network access to PyPI.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    PROVIDER=mock \
    HOST=0.0.0.0 \
    PORT=8000 \
    DATABASE_URL=sqlite:///./data/chaintrace.db

WORKDIR /app

# Optional FastAPI mode: uncomment to install (requires network at build time).
# COPY backend/requirements.txt /app/backend/requirements.txt
# RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend/ /app/backend/
COPY frontend/ /app/frontend/
COPY tests/ /app/tests/
COPY run_tests.py /app/run_tests.py

RUN mkdir -p /app/data /app/reports/generated

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=4).status==200 else 1)"

CMD ["python3", "backend/main.py", "--stdlib", "--host", "0.0.0.0", "--port", "8000"]
