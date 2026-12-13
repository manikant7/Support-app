# Build from the repository root: docker build -f apps/web/Dockerfile .
FROM node:24-alpine AS dev
RUN npm install --global pnpm@12.29.0
WORKDIR /repo
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml .prettierrc.json .prettierignore ./
COPY apps/web/package.json apps/web/
COPY apps/e2e/package.json apps/e2e/
COPY packages/api-client/package.json packages/api-client/
RUN pnpm install --frozen-lockfile
COPY apps/web apps/web
COPY apps/e2e apps/e2e
COPY packages/api-client packages/api-client
# The help in the app is made from some of these.
COPY docs docs
EXPOSE 8080
CMD ["pnpm", "--filter", "@support-app/web", "dev", "--host", "0.0.0.0"]

FROM dev AS build
RUN pnpm --filter @support-app/web build

FROM nginx:stable-alpine AS runtime
# Apply security fixes newer than the base image, retrying because downloads can stall.
# Then give the unprivileged nginx user the few paths it writes to.
RUN for attempt in 1 2 3; do timeout 60 apk upgrade --no-cache && break; [ "$attempt" -lt 3 ]; done \
    && sed -i -e '/^user /d' -e 's|^pid .*|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
    && chown -R nginx:nginx /var/cache/nginx /etc/nginx/conf.d
# Fills in NGINX_LOCAL_RESOLVERS from the container's DNS settings.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 API_UPSTREAM=http://api:8000
COPY apps/web/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /repo/apps/web/dist /usr/share/nginx/html
USER nginx
EXPOSE 8080
