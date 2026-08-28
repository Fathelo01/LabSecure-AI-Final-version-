# =========================================================
# Stage 1: Build React + Vite Frontend
# =========================================================
FROM node:20-alpine AS frontend-builder
WORKDIR /app/frontend

COPY frontend/package*.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# =========================================================
# Stage 2: Python Backend & Runtime Image
# =========================================================
FROM python:3.12-slim AS runtime

# Install system dependencies for OpenCV and networking
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python requirements
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application configuration and backend code
COPY config.yaml .
COPY backend/ ./backend/

# Copy compiled frontend from Stage 1
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

# Run as an unprivileged user. A container that reads camera streams and holds
# biometric keys should not also have root in its own namespace.
RUN useradd --system --create-home --uid 10001 labsecure \
    && mkdir -p /app/backend/core/keys /app/backend/models \
    && chown -R labsecure:labsecure /app
USER labsecure

# Expose HTTP / WebSocket port
EXPOSE 8000

# Environment defaults
ENV PYTHONUNBUFFERED=1
ENV PORT=8000
ENV LABSECURE_KEY_DIR=/app/backend/core/keys

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# Start FastAPI application
CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
