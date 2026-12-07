
# ==========================================
# KHOSTER - BACKEND DOCKERFILE
# ==========================================

FROM python:3.12-slim

# Python runtime configuration
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1
ENV PIP_DISABLE_PIP_VERSION_CHECK=1

# Application working directory
WORKDIR /app

# Install system certificates
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt ./requirements.txt

RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt

# Create an unprivileged application user
RUN groupadd --system khoster \
    && useradd --system \
       --gid khoster \
       --home-dir /app \
       --no-create-home \
       khoster

# Copy the application source
COPY --chown=khoster:khoster . .

# Run without root privileges
USER khoster

# FastAPI port
EXPOSE 8000

# Start the application
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
