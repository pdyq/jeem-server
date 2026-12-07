# Jeem server

The public web side of [Jeem](https://github.com/pdyq/Jeem): a small
signature-fixture staging server, a desktop upload page, and a KaiOS install
page.

The server runs on port **8002**. It is designed to sit behind a Cloudflare
Tunnel at `jeem.pdyq.fyi` while remaining reachable from a phone on the same
Wi-Fi network.

## What it does

- **Desktop:** upload an application ZIP. The server validates the manifest,
  applies the same signature test fixture as Jeem, stores the package, and
  returns a four-digit code.
- **Phone on the same network:** enter the displayed address (`http://<lan-ip>:8002`)
  and code in Jeem's **Remote** tab. AppsManager downloads the package directly
  from this server.
- **KaiOS browser:** the page detects KaiOS and shows an **Install Jeem**
  action. It uses the Firefox OS/KaiOS package-install escalation
  (`navigator.mozApps.installPackage`) when available, with a ZIP download
  fallback. Some KaiOS builds also require the site origin in
  `apps.serviceCenter.allowedOrigins` before the browser permits package
  installation; add `https://jeem.pdyq.fyi` there if the install call is
  blocked.

Codes expire after ten minutes by default. Uploads are capped at 100 MiB and
rate-limited to 20 per minute per client address.

## Run locally

```sh
cd server
./run.sh
```

That starts:

- the desktop page at `http://127.0.0.1:8002/`
- the LAN page at `http://<your-lan-ip>:8002/`
- the tunnel target at `http://127.0.0.1:8002`

Useful options:

```sh
./run.sh --base-url http://192.168.1.20:8002
./run.sh --ttl 600
./run.sh --no-sign
```

`--base-url` sets the phone-facing address used in update manifests. Leave it
unset to let the server guess the LAN address. `--no-sign` rejects unsigned
packages instead of applying the fixture.

## Release package

The KaiOS install screen serves `releases/Jeem.zip`. Replace it with a new
signed Jeem build when the app is released:

```sh
cp ../dist/Jeem-signature-fixture.zip releases/Jeem.zip
```

Do not commit generated `releases/application.zip` or
`releases/update.webmanifest`; they are created at startup.

## Cloudflare Tunnel

You need the `jeem.pdyq.fyi` zone active on Cloudflare, then:

```sh
brew install cloudflared
cloudflared tunnel login
cloudflared tunnel create jeem
cloudflared tunnel route dns jeem jeem.pdyq.fyi
```

Copy the generated tunnel UUID into `cloudflared.yml`, or use the dashboard
flow. The config in this repo maps the public hostname to the local port:

```yaml
tunnel: jeem
credentials-file: /Users/YOU/.cloudflared/<UUID>.json
ingress:
  - hostname: jeem.pdyq.fyi
    service: http://127.0.0.1:8002
  - service: http_status:404
```

Run it:

```sh
cloudflared tunnel --config cloudflared.yml run jeem
```

Verify:

```sh
curl https://jeem.pdyq.fyi/health
```

The public site is HTTPS, but the phone-facing install URL is the server's LAN
address (`http://192.168.x.x:8002`). The phone and server must be on the same
network for that path. If you want the phone to install over the public
hostname instead, start the server with `--base-url https://jeem.pdyq.fyi`.

Keep the server running with `launchd`, `systemd`, Docker, or another process
supervisor. Do not expose port 8002 directly to the internet; let the tunnel be
the only public ingress.

## Routes

| Route | Purpose |
| --- | --- |
| `GET /` | Desktop upload page |
| `GET /health` | Liveness check |
| `GET /api/config` | LAN/public addresses, limits, release info |
| `POST /api/stage` | Raw ZIP body; returns code and phone URLs |
| `GET /api/apps/<code>` | Resolve an unexpired code |
| `GET /apps/<namespace>/update.webmanifest` | Staged update manifest |
| `GET /apps/<namespace>/application.zip` | Staged package |
| `GET /jeem/update.webmanifest` | Jeem release manifest for KaiOS install |
| `GET /jeem/application.zip` | Jeem release package |

## Security notes

This is a public upload endpoint. It validates ZIP structure and manifests,
applies the test fixture, rate-limits clients, and stores packages only for the
code TTL. It is still a convenience service, not a trust boundary. The
signature fixture copies a public CMS container and is **not** authentic
signing; acceptance depends on the target firmware.

## Tests

```sh
python3 -m unittest discover -s tests -v
```
