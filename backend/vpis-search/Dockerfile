FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY vpis_search ./vpis_search
RUN pip install --no-cache-dir .
EXPOSE 8017
CMD ["uvicorn", "vpis_search.api:app", "--host", "0.0.0.0", "--port", "8017"]
