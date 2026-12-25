FROM python:3.13-slim
# NOUS2=1 βάζει και το PyTorch για τη Νους 2 (μεγάλο κατέβασμα): docker compose build --build-arg NOUS2=1
ARG NOUS2=0
RUN pip install --no-cache-dir numpy && useradd --create-home kombos && mkdir /data && chown kombos /data && \
    if [ "$NOUS2" = "1" ]; then pip install --no-cache-dir torch tokenizers regex transformers safetensors; fi
WORKDIR /app
COPY kombos_server.py core.py nous.py nous2.py ./
COPY web ./web
ENV KOMBOS_DATA=/data PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER kombos
EXPOSE 8090
VOLUME /data
HEALTHCHECK CMD ["python", "kombos_server.py", "status"]
CMD ["python", "kombos_server.py"]
