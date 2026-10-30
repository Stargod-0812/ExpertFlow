# Optional deployment path; Docker was unavailable in the delivery environment.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 EXPERTFLOW_CONTAINER=1
WORKDIR /app
COPY expertflow/ /app/expertflow/
COPY web/ /app/web/
COPY run.py /app/run.py
RUN mkdir -p /app/data && chown -R 10001:10001 /app/data
USER 10001:10001
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)"
ENTRYPOINT ["python", "run.py", "--container", "--data-dir", "/app/data"]
CMD ["--mode", "demo"]
