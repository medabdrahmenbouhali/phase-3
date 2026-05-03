FROM python:3.11-slim

WORKDIR /app

# No extra deps — stdlib only
COPY app.py .

ENV IOT_SERVER_HOST=0.0.0.0
ENV IOT_SERVER_PORT=8000
ENV IOT_DATA_DIR=/data

EXPOSE 8000

CMD ["python", "app.py"]
