FROM python:3.12-slim
WORKDIR /srv
# LibreOffice makes the PDFs, Tesseract reads scans in Persian and English, Noto has the Persian letters
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui libreoffice-calc-nogui \
      tesseract-ocr tesseract-ocr-fas fonts-noto-core fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
COPY file_tools ./file_tools
RUN pip install --no-cache-dir .
ENV DATA_DIR=/data
VOLUME /data
# Which service runs, and on which port, is set in the compose file
CMD ["uvicorn", "file_tools.excel:app", "--host", "0.0.0.0", "--port", "8013"]
