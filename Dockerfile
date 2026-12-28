FROM python:3.14-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-liberation \
    fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

# The web interface. It has no password, so only publish this port to people you trust
ENV WEB_HOST=0.0.0.0
EXPOSE 8080

CMD ["python", "src/watcher.py"]
