FROM python:3.13-slim
# cryptography 51 deprecates DSA, which spiffe 0.4.0 still imports, and prints
# a warning on every run. 50.0.2 keeps the output clean.
RUN pip install --no-cache-dir strands-agents[anthropic]==1.69.0 anthropic==2.20.0 mcp==2.3.0 spiffe==0.4.0 httpx==0.29.0 cryptography==50.0.2 \
    opentelemetry-distro==0.67b1 opentelemetry-exporter-otlp-proto-grpc==1.46.1 opentelemetry-sdk==1.46.1
COPY server.py agent.py mcp_call.py model.py whoami.py /app/
WORKDIR /app
