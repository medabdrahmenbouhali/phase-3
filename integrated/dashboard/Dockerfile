FROM python:3.11-slim

WORKDIR /app

COPY dashboard/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy dashboard code + pipeline modules (data_loader imports them)
COPY dashboard/ /app/dashboard
COPY pipeline/ /app/pipeline

ENV PYTHONPATH=/app
ENV NORMALIZED_DATA_PATH=/data/normalized.csv
ENV KPI_PATH=/data/kpis.json

EXPOSE 8501

CMD streamlit run /app/dashboard/app.py \
    --server.port=8501 \
    --server.address=0.0.0.0 \
    --server.headless=true \
    --browser.gatherUsageStats=false
