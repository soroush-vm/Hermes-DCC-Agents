# Keep this version equal to the playwright version in requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.66.1-noble
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt
COPY app ./app
RUN mkdir /data && chown pwuser:pwuser /data
USER pwuser
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8020
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python3 -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8020/health', timeout=4)"
CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8020", "--no-access-log"]
