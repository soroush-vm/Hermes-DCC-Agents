FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY dcc_filing ./dcc_filing
RUN pip install --no-cache-dir .
ENV PLAN_DIR=/data/plans
VOLUME /data
EXPOSE 8010
CMD ["uvicorn", "dcc_filing.api:app", "--host", "0.0.0.0", "--port", "8010"]
