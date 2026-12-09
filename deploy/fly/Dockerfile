# The public demo gateway: offline tiers only (tier 1 regex, tier 2 the locally
# trained classifier), in front of a stand-in provider that never calls a model.
# Built from the source tree, so it does not depend on a published package.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY pyproject.toml LICENSE ./
COPY hider ./hider
COPY templates ./templates
COPY deploy/fly ./deploy/fly
RUN useradd --system --uid 10001 hider && chown -R hider /app
USER hider
EXPOSE 8080
CMD ["/app/deploy/fly/start.sh"]
