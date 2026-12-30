FROM python:3.14-alpine AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY boox_drop ./boox_drop
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.14-alpine
LABEL org.opencontainers.image.title="BooxDrop" \
      org.opencontainers.image.description="Library manager for Onyx BOOX e-readers over BOOX Drop: the web panel" \
      org.opencontainers.image.source="https://github.com/alirezaazadi/BooxDrop" \
      org.opencontainers.image.licenses="MIT"
RUN apk upgrade --no-cache \
 && pip uninstall --yes --root-user-action=ignore pip \
 && adduser -S -D -H -u 10001 booxdrop
COPY --from=build /install /usr/local
USER booxdrop
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/status', timeout=4)"
# Set BOOX_URL=http://<reader-ip>:8085, or run with host networking so the panel can scan the LAN.
ENTRYPOINT ["booxdrop", "web", "--host", "0.0.0.0", "--no-browser"]
CMD []
