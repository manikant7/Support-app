# The version must match @playwright/test in package.json.
FROM mcr.microsoft.com/playwright:v1.66.0-noble
RUN npm install --global pnpm@12.29.0
WORKDIR /repo
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json apps/web/
COPY apps/e2e/package.json apps/e2e/
COPY packages/api-client/package.json packages/api-client/
RUN pnpm install --frozen-lockfile --filter @support-app/e2e
COPY apps/e2e apps/e2e
WORKDIR /repo/apps/e2e
CMD ["pnpm", "test"]
