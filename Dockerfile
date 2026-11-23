# Runs the tests and the parity check. OFBiz isn't needed.
FROM python:3.13-slim

RUN pip install --no-cache-dir uv==0.13.6
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project
COPY . .
RUN uv sync --frozen
RUN uv sync --frozen --project app
