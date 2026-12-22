# Traefik Hardening & CrowdSec Setup (LXC 104)

**Container:** VMID `104` (`192.168.50.240`, Debian 13 Trixie, Traefik `3.8.0`)  
**Updated:** 2026-12-09

## Overview

Inbound WAN web traffic is consolidated onto port `443` (`websecure`) with wildcard Let's Encrypt TLS (`*.na-fis.duckdns.org`, DNS-01 via DuckDNS) and protected by CrowdSec, rate limiting, security headers, and LAN-only IP allowlisting.

- **Backups on LXC 104:**
  - `/etc/traefik/traefik.yaml.bak_pre_harden`
  - `/etc/traefik/conf.d/services.yaml.bak_pre_harden`
  - `/etc/crowdsec/config.yaml.bak_capi_on` (pre-CAPI-disable backup)
- **Credentials:** DuckDNS token is in `/etc/traefik/traefik.env` and the CrowdSec bouncer API key is in `/etc/traefik/conf.d/services.yaml` on LXC `104` (never committed to docs).

## Router Port Forwarding (ASUS RT-BE92U)

- `443/TCP` → `192.168.50.240:443` (Traefik `websecure`)
- `32400/TCP` → `192.168.50.241:32400` (Plex direct, bypasses Traefik)
- Legacy raw service port-forwards (`5055`, `4480`, `8123`, `2283`) and plain-HTTP WAN routers (`*-wan-http`) were removed.

## Exposed WAN Domains (`websecure` / `:443`)

The bare root `na-fis.duckdns.org` is intentionally **not** routed (returns `404`), while `ha-wan` maintains the wildcard SAN certificate (`na-fis.duckdns.org` + `*.na-fis.duckdns.org`):

| Service | WAN URL | Backend |
|---|---|---|
| Home Assistant | `https://ha.na-fis.duckdns.org` | `http://192.168.50.245:80/` |
| Overseerr | `https://seerr.na-fis.duckdns.org` | `http://10.10.10.243:5055/` |
| Nextcloud | `https://nextcloud.na-fis.duckdns.org` | `https://192.168.50.246/` |
| Immich | `https://immich.na-fis.duckdns.org` | `http://192.168.50.247:2283/` |

> **Nextcloud note:** `nextcloud.na-fis.duckdns.org` was added to Nextcloud's `trusted_domains` on LXC `106` via `occ config:system:set trusted_domains 12 --value=nextcloud.na-fis.duckdns.org`.

## Traefik Security Configuration

- **Static config (`/etc/traefik/traefik.yaml`):**
  - `api.insecure: false` (port `:8080` closed; dashboard served via `https://traefik.lan` using `api@internal`).
  - `web` (`:80`) redirects to `websecure` (`:443`).
  - `crowdsec-bouncer` plugin (`github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin` `v1.3.5`).
- **Dynamic config (`/etc/traefik/conf.d/services.yaml`):**
  - `tls.options.default`: `minVersion: VersionTLS12` with ECDHE GCM/ChaCha20 cipher suites.
  - `crowdsec-bouncer`: `stream` mode querying CrowdSec LAPI on `127.0.0.1:8089`, with `clientTrustedIPs` for `127.0.0.1/32`, `192.168.50.0/24`, `10.10.10.0/24`.
  - `rate-limit`: `average: 100`, `burst: 200`, `period: 1s` on WAN routers.
  - `sec-headers`: HSTS (`31536000`, `includeSubDomains`), `contentTypeNosniff: true`, `customFrameOptionsValue: SAMEORIGIN`, `referrerPolicy: strict-origin-when-cross-origin`.
  - `lan-only`: `ipAllowList` (`127.0.0.1/32`, `192.168.50.0/24`, `10.10.10.0/24`, `100.64.0.0/10` Tailscale) applied to all `*.lan` routers.

## CrowdSec (LXC 104)

- Package: `crowdsec` (`1.4.6`) with `crowdsecurity/traefik` collection (`base-http-scenarios`, `http-cve`, `traefik-logs`).
- LAPI listen URI: `127.0.0.1:8089` (`/etc/crowdsec/config.yaml` and `/etc/crowdsec/local_api_credentials.yaml`, moved from `8080`).
- **Central API (CAPI) disabled (2026-12-22):** `api.server.online_client` is commented out in `/etc/crowdsec/config.yaml` so shared VPN exit IPs are not blocked by the community blocklist; local Traefik detections/bans remain active. To re-enable, uncomment `online_client` / `credentials_path` (or restore `/etc/crowdsec/config.yaml.bak_capi_on`) and run `systemctl restart crowdsec`.
- Log acquisition: `/etc/crowdsec/acquis.d/traefik.yaml` watching `/var/log/traefik/access.log` (`type: traefik`).
- Useful checks on LXC `104`:
  - `cscli bouncers list`
  - `cscli decisions list`
  - `cscli metrics`
