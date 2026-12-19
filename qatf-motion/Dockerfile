# qatf-motion: the Remotion render service. Reached by the backend at
# http://motion:3001 on the compose network; it publishes no port, because the
# server has no authentication.
# trixie, not the default bookworm: drawing on the graphics card under Docker
# Desktop goes through Mesa's D3D12 driver, and bookworm's Mesa 22 cannot use it.
FROM node:22-trixie-slim AS base

# Chrome headless shell's system libraries, per Remotion's Linux dependency
# list (Debian), and Mesa for MOTION_GPU. ca-certificates lets the one-off browser download below verify TLS.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates \
      libnss3 libdbus-1-3 libatk1.0-0 libgbm-dev libasound2 libxrandr2 \
      libxkbcommon-dev libxfixes3 libxcomposite1 libxdamage1 \
      libatk-bridge2.0-0 libpango-1.0-0 libcairo2 libcups2 \
      libgl1-mesa-dri libegl1 libegl-mesa0 libgles2 libgl1 \
 && rm -rf /var/lib/apt/lists/*

# Same uid as the backend (qatf-backend/Dockerfile): both write into the shared
# /data volume, and a root-owned file there is one the backend cannot delete.
# Chrome runs as this user too, not as root.
RUN groupadd --gid 10001 qatf \
 && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin qatf \
 && mkdir /app && chown qatf:qatf /app
USER qatf
WORKDIR /app
COPY --chown=qatf:qatf package.json package-lock.json ./
RUN npm ci --omit=dev
COPY --chown=qatf:qatf . .

# Everything the render needs is fetched here, once: the browser and the bundle.
# Nothing is downloaded at render time.
RUN npx remotion browser ensure && npm run build

# 0.0.0.0 so the backend can reach it. Safe only because compose publishes no port.
ENV MOTION_ROOT=/data \
    MOTION_HOST=0.0.0.0
EXPOSE 3001

# Throwaway stage for `docker build --target test`: the dev dependencies and the
# suite, run on Linux where the file-symlink tests do not skip.
FROM base AS test
RUN npm ci
CMD ["npx", "vitest", "run"]

FROM base AS final
CMD ["node", "server.mjs"]
