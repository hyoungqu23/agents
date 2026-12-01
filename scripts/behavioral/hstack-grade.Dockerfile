FROM node:24-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends chromium git python3 \
    && rm -rf /var/lib/apt/lists/* \
    && npm install --prefix /opt/browser --omit=dev playwright-core@1.56.1
ENV PLAYWRIGHT_MODULE=/opt/browser/node_modules/playwright-core \
    CHROMIUM_EXECUTABLE=/usr/bin/chromium
USER node
