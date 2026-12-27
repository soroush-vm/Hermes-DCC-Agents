FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY pc_bridge.py ./
ENV DATA_DIR=/data
VOLUME /data
# One worker: the connected PCs are kept in memory
CMD ["uvicorn", "pc_bridge:app", "--host", "0.0.0.0", "--port", "8016", "--no-access-log"]
