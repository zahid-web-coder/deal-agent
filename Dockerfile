FROM python:3.12-slim
RUN useradd --create-home app
WORKDIR /app
COPY pyproject.toml ./
COPY deal_agent ./deal_agent
RUN pip install --no-cache-dir .
RUN mkdir data results && chown app data results
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "deal_agent.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
