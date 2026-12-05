# Caddy with the DuckDNS DNS-challenge module, so it can get a Let's Encrypt certificate
# without ports 80/443 (those belong to another project on the VPS).
FROM caddy:2-builder AS build
RUN xcaddy build --with github.com/caddy-dns/duckdns

FROM caddy:2
LABEL project=aethermind-bot
COPY --from=build /usr/bin/caddy /usr/bin/caddy
COPY Caddyfile /etc/caddy/Caddyfile
