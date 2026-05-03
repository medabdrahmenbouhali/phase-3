FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Default: run pipeline once, write outputs to /data, then exit.
# The entrypoint can be overridden to watch for new Track A files.
CMD ["python", "main.py"]
