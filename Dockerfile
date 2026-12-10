# Hider gateway: the redacting OpenAI-compatible proxy, offline tiers only.
#
#   docker build -t hider-gateway .
#   docker run --rm -p 8787:8787 hider-gateway --upstream https://api.openai.com
#
# The image holds no provider key: the caller's Authorization header is passed
# through untouched. Tier 1 (regex) and tier 2 (the locally trained
# classifier) run in-process; no model is downloaded and no LLM is called by
# the gateway itself. State (vault, decision log) goes to /data, a volume.

FROM python:3.12-slim AS build
WORKDIR /src
RUN pip install --no-cache-dir build
COPY pyproject.toml README.md LICENSE ./
COPY hider ./hider
COPY templates ./templates
RUN python -m build --wheel --outdir /dist

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HIDER_HOME=/data
COPY --from=build /dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl && rm /tmp/*.whl \
    && useradd --system --uid 10001 --home-dir /data --create-home hider
USER hider
VOLUME ["/data"]
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8787/healthz', timeout=4).status == 200 else 1)"
# Binds every interface inside the container; publish the port deliberately.
ENTRYPOINT ["hider", "proxy", "--listen", "0.0.0.0:8787"]
CMD ["--upstream", "https://api.openai.com"]
