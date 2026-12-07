
# ==========================================
# KHOSTER - BACKEND DOCKERFILE
# ==========================================

FROM python:3.12-slim

# Python configuration
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1

# Application directory
WORKDIR /app

# Install dependencies
COPY requirements.txt .

RUN python -m pip install --upgrade pip \
    && pip install -r requirements.txt

# Create an unprivileged application user
RUN groupadd --system khoster \
    && useradd --system --gid khoster --home-dir /app khoster

# Copy backend source code
COPY --chown=khoster:khoster . .

# Run without root privileges
USER khoster

# Backend port
EXPOSE 8000

# Start FastAPI
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
