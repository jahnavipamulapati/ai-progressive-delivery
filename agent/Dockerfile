# Build from the repo root:  docker build -f agent/Dockerfile .
# The layout matches the source tree, because main.py finds
# deploy-state/last-known-good.json relative to its own location.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv/agent

COPY agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY agent/incident_agent ./incident_agent
COPY deploy-state /srv/deploy-state

# run as a non-root user
USER 10001

EXPOSE 8080
CMD ["uvicorn", "incident_agent.main:app", "--host", "0.0.0.0", "--port", "8080"]
