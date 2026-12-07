# Jeem server

<img src="static/icons/icon-112.png" width="96" height="96" alt="Jeem logo">

The public web side of [Jeem](https://github.com/pdyq/Jeem), version **1.0.1**:
a small signature-fixture staging server, a desktop upload page, and a KaiOS
install page. The hosted site is **[jeem.pdyq.fyi](https://jeem.pdyq.fyi)**.

<img src="docs/screenshots/relay.png" width="720" alt="Jeem staging page after running the relay locally, with a staged package and four-digit code">

The server runs on port **8002**. The hosted instance sits behind a Cloudflare
Tunnel at `jeem.pdyq.fyi` and runs with `--no-stage`: it serves the page and
the official Jeem release, and rejects uploads. Staging belongs to an instance
you run yourself, because the phone downloads the package from whichever machine
staged it — so the two must share a Wi-Fi network.

## Use the hosted site

<img src="docs/screenshots/hosted.png" width="720" alt="Hosted page showing phone install steps and self-hosting instructions instead of the uploader">

### On a KaiOS phone

1. Open **[jeem.pdyq.fyi](https://jeem.pdyq.fyi)** in the phone browser.
2. Select **Install Jeem** and accept the AppsManager prompt if it appears.
3. If the page shows **Finish installation**, select **Open System Page**, then
   type these commands in the System page's address bar, in order:

   ```text
   javascript:document.createElement('script')
   javascript:document.write(name)
   ```

   The second command starts the JScalated loader staged by the page.

Keep the phone online. The page downloads the test-signed build from the latest
GitHub release. The System-page path requires a KaiOS 3.x build affected by the
JScalated vulnerability, and the firmware must accept the test signature.

### On a computer

The hosted site does not accept uploads. Run the relay on your own machine:

```sh
git clone https://github.com/pdyq/Jeem
cd Jeem/server
./run.sh
```

1. Open the address it prints, such as `http://192.168.1.5:8002`, and drop an
   application ZIP on the upload panel.
2. Select **Stage package** and note the four-digit **code** and **address**.
3. On the phone, open Jeem → **Remote**, enter the address and code, then press
   **Install**.

The phone and computer must be on the same Wi-Fi network. Codes expire after ten
minutes by default.

## What it does

- **Desktop (self-hosted instance only):** upload an application ZIP. The
  server validates the manifest, applies the same signature test fixture as
  Jeem, stores the package, and returns a four-digit code.
- **Phone on the same network:** enter the displayed address (`http://<lan-ip>:8002`)
  and code in Jeem's **Remote** tab. AppsManager downloads the package directly
  from this server.
- **KaiOS browser:** the page detects KaiOS and shows **Install Jeem**. It
  tries `navigator.mozApps.installPackage` first. If the browser hides that
  API, it stages the JScalated System-page loader, then installs through the
  on-phone AppsManager service. The loader is carried in `window.name`; after
  opening `system.localhost`, enter the two `javascript:` commands shown on
  the page. The update manifest points at the latest
  [pdyq/Jeem](https://github.com/pdyq/Jeem) GitHub release asset. This path
  requires a KaiOS 3.x build affected by the JScalated vulnerability and still
  depends on the phone accepting the test signature.

Codes expire after ten minutes by default. Uploads are capped at 100 MiB and
rate-limited to 20 per minute per client address. A package must also stay under
64 MiB uncompressed and 2000 ZIP entries, checked from the central directory
before anything is decompressed. Stale staged packages are swept from disk at
startup, so a restart cannot leave a public package URL behind.

`--no-stage` turns the staging side off entirely: uploads are refused, staged
package routes 404, and the desktop page shows self-hosting instructions instead
of the uploader. The installed LaunchAgent uses it; export `JEEM_STAGING=1`
before `./install-launchd.sh` to install an agent that accepts uploads.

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
./run.sh --no-stage
./run.sh --jeem-release-url ""
```

`--base-url` sets the phone-facing address used in update manifests. Leave it
unset to let the server guess the LAN address. `--no-sign` rejects unsigned
packages instead of applying the fixture. `--no-stage` serves the page and the
release without accepting uploads. `--jeem-release-url` overrides the package
URL baked into the KaiOS update manifest; an empty value serves the relay's local
`releases/application.zip` instead of GitHub.

## Run on login (macOS)

Install per-user LaunchAgents so the relay and its Cloudflare Tunnel start at
login and restart if they exit:

```sh
cd server
./install-launchd.sh
./install-cloudflared.sh
```

`install-launchd.sh` installs the relay with `--no-stage` and `python3 -u`, so
the public instance never accepts uploads and its access log is written
unbuffered. Set `JEEM_STAGING=1` in the environment before running it if you
want an agent that also stages packages on this machine.

The agent labels are `fyi.pdyq.jeem-server` and `fyi.pdyq.jeem-tunnel`. Logs go
to `~/Library/Logs/jeem-server.*.log` and `jeem-tunnel.*.log`. Remove them with:

```sh
launchctl bootout "gui/$(id -u)/fyi.pdyq.jeem-server"
launchctl bootout "gui/$(id -u)/fyi.pdyq.jeem-tunnel"
rm ~/Library/LaunchAgents/fyi.pdyq.jeem-server.plist
rm ~/Library/LaunchAgents/fyi.pdyq.jeem-tunnel.plist
```

`install-cloudflared.sh` expects `cloudflared.yml` and the credentials file it
references to already exist. The token-based `com.cloudflare.cloudflared`
daemon is separate and is not modified.

## Release package

The KaiOS install page installs the test-signed build from the latest GitHub
release:

```
https://github.com/pdyq/Jeem/releases/latest/download/Jeem-signature-fixture.zip
```

The `pdyq/Jeem` `v1.0.0` release also publishes the unsigned `Jeem.zip` for
people who sign packages themselves. The relay reads `releases/Jeem.zip` at
startup for the version, display name, and package size used by the update
manifest and `/api/config`. Keep that file in sync with the signed GitHub asset:

```sh
cp ../dist/Jeem-signature-fixture.zip releases/Jeem.zip
```

The KaiOS install will fail until the `pdyq/Jeem` repository and its
`Jeem-signature-fixture.zip` release asset exist. To serve the relay's local
signed copy instead (for LAN or offline use), start the server with
`--jeem-release-url ""`.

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
| `GET /` | Install page, or the upload page on a staging instance |
| `GET /health` | Liveness check |
| `GET /api/config` | LAN/public addresses, limits, `staging` flag, release info |
| `POST /api/stage` | Raw ZIP body; returns code and phone URLs — **403 with `--no-stage`** |
| `GET /api/apps/<code>` | Resolve an unexpired code — **404 with `--no-stage`** |
| `GET /apps/<namespace>/update.webmanifest` | Staged update manifest — **404 with `--no-stage`** |
| `GET /apps/<namespace>/application.zip` | Staged package — **404 with `--no-stage`** |
| `GET /jeem/update.webmanifest` | Jeem release manifest for KaiOS install |
| `GET /jeem/application.zip` | Jeem release package |

## Security notes

The hosted instance is a static page plus the official release; it accepts no
uploads and holds no user packages. A staging instance you run yourself is a
LAN tool: it validates ZIP structure before decompressing, caps declared
expansion, rate-limits by client address, sweeps stale packages at startup, and
serves a staged package only while its code is live. It is still a convenience
service, not a trust boundary. The signature fixture copies a public CMS
container and is **not** authentic signing; acceptance depends on the target
firmware.

If you put a staging instance behind a public tunnel, note that the rate limiter
keys on the peer address, which is the tunnel's loopback address for every
request — all traffic then shares one bucket. Terminate or throttle at the edge
instead.

## Credits and license

- System-page loader and AppsManager install flow:
  [`JScalated`](https://github.com/Garbagebuild/JScalated) (MIT, Copyright 2026
  Samuel Erwin); see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
- Sideloading approach and local signing/hosting reference:
  [`kai-sideload`](https://github.com/Samenal-sys/kai-sideload).
- App: [`pdyq/Jeem`](https://github.com/pdyq/Jeem) (MIT).
- Server source: [`LICENSE`](LICENSE) (MIT).

## Tests

```sh
python3 -m unittest discover -s tests -v
```
