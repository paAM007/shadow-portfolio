# syntax=docker/dockerfile:1
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
# Behind a TLS-inspecting corporate proxy: docker build --secret id=extra_ca,src=/path/to/corp-ca.pem frontend
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; \
    npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# Static files plus a reverse proxy to the API, so the browser sees one origin.
FROM nginxinc/nginx-unprivileged:mainline-alpine
# Mainline nginx gets security fixes first; apk upgrade picks up Alpine fixes released after the base image.
USER root
RUN apk upgrade --no-cache
USER 101
COPY --from=build /web/dist /usr/share/nginx/html
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
ENV API_UPSTREAM=api:8000 OIDC_ORIGIN="" NGINX_RESOLVER=127.0.0.11
EXPOSE 8080
