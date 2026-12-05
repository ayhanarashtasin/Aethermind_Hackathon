# Deploying to the VPS

Everything (engine, API, dashboard, SQLite database) runs in **one container**, `aethermind-bot`, as its own
Docker Compose project in `/opt/aethermind-bot`. It shares nothing with other projects on the server: own network,
own port (8100, bound to localhost; ports 80/443 stay with the other project's Caddy), own data folder
(`/opt/aethermind-bot/data`), CPU capped at 1.5 cores and memory at 2 GB.

## How deploys happen

**Push to `main` → live in about 1–2 minutes.** A systemd timer on the VPS (`aethermind-deploy.timer`) checks
GitHub every minute. When `main` has a new commit it runs `deploy/autodeploy.sh`: check out the commit,
`docker compose up -d --build`, remove this project's old images. A failed build leaves the running container
as it was and is retried on the next tick. GitHub Actions runs the tests on every push (`.github/workflows/tests.yml`).
No server credentials are stored in GitHub.

## Viewing the dashboard

- **HTTPS (current): https://aethermind-bot.duckdns.org:8443** — a second container, `aethermind-caddy`
  (`deploy/caddy/`), gets a Let's Encrypt certificate through a DuckDNS DNS challenge, so it needs neither
  port 80 nor 443. It is enabled by the server's `/opt/aethermind-bot/.env` (never committed):
  ```
  COMPOSE_PROFILES=https
  BOT_DOMAIN=aethermind-bot.duckdns.org
  DUCKDNS_TOKEN=<token of the DuckDNS account that owns the domain>
  ```
- **Private:** `ssh -L 8100:127.0.0.1:8100 root@<server IP>`, then open http://localhost:8100
- **Plain HTTP (also on, http://201.18.197.40:8100):** on the VPS, `echo BOT_BIND=0.0.0.0 > /opt/aethermind-bot/.env`, then
  `cd /opt/aethermind-bot && docker compose up -d`. Dashboard: `http://<server IP>:8100`.
  The dashboard has no login; it is paper trading only.

## Useful commands (on the VPS)

```sh
cd /opt/aethermind-bot
docker compose ps                          # status
docker compose logs -f                     # bot logs
journalctl -u aethermind-deploy -n 50      # deploy history
bash deploy/autodeploy.sh --force          # redeploy now
docker stats aethermind-bot                # CPU / memory
```

## First-time install (already done)

```sh
git clone https://github.com/ayhanarashtasin/Aethermind_Hackathon.git /opt/aethermind-bot
cp /opt/aethermind-bot/deploy/aethermind-deploy.{service,timer} /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now aethermind-deploy.timer
bash /opt/aethermind-bot/deploy/autodeploy.sh --force
```

## Removing it after the hackathon

```sh
systemctl disable --now aethermind-deploy.timer
rm /etc/systemd/system/aethermind-deploy.{service,timer} && systemctl daemon-reload
cd /opt/aethermind-bot && docker compose down --rmi all
docker volume rm aethermind-bot_caddy_data aethermind-bot_caddy_config
rm -rf /opt/aethermind-bot /var/lib/aethermind-bot
```

Then remove the `aethermind-deploy` line from `/root/.ssh/authorized_keys`.
