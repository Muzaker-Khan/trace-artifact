# Runs check/recompute.py over the repository mounted at /artifact. The script needs Python alone.
FROM python:3.12-slim
COPY recompute.py /check/recompute.py
ENTRYPOINT ["python", "/check/recompute.py", "/artifact"]
