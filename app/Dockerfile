FROM python:3.12-slim

# git: o vault e um repositorio. ffmpeg: converte o audio do Slack pro WAV/OGG
# que o ASR do DeepSeek aceita.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates ffmpeg \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENTRYPOINT ["python", "main.py"]
