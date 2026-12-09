# Jeem server

<img src="static/icons/icon-112.png" width="96" height="96" alt="Jeem logo">

The public web side of [Jeem](https://github.com/pdyq/Jeem), version **1.2.1**:
a small signature-fixture staging server, a desktop upload page, and a KaiOS
install page. The hosted site is **[jeem.pdyq.fyi](https://jeem.pdyq.fyi)**.

<img src="docs/screenshots/relay.png" width="720" alt="Jeem staging page after running the relay locally, with a staged package and four-digit code">

The server runs on port **8002**. The hosted instance sits behind a Cloudflare
Tunnel at `jeem.pdyq.fyi` and stages packages for anyone who visits it: uploads
live in memory, codes last **three minutes**, and a code **burns once the
package has been delivered** — one install per staged package.

Because the hosted instance advertises `https://jeem.pdyq.fyi` as its base URL,
a phone can fetch a staged package over the internet — no shared Wi-Fi needed.
A local run advertises its LAN address instead.

## Use the hosted site

<img src="docs/screenshots/hosted.png" width="720" alt="Hosted upload page for staging a package">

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

Open the site and stage a ZIP — the phone can then install it from anywhere:

1. Drop an application ZIP and select **Stage package**.
2. Note the four-digit **code**.
3. On the phone, open Jeem → **Remote** → `jeem.pdyq.fyi`, enter the code, and
   press **Install**.

The code works for one delivery. As soon as the phone downloads the package the
code stops resolving, the desktop page switches to **Code used**, and the
package URL closes after a short retry window. Codes also expire after three
minutes if nobody uses them.

To keep packages on your own network instead, run the relay locally:

```sh
git clone https://github.com/pdyq/Jeem
cd Jeem/server
./run.sh
```

The address it prints, such as `http://192.168.1.5:8002`, works the same way,
but the phone must be on that Wi-Fi network.

## What it does

- **Desktop:** upload an application ZIP. The server validates the manifest,
  applies the same signature test fixture as Jeem, holds the package in memory,
  and returns a four-digit single-use code.
- **Phone:** enter the displayed address (`https://jeem.pdyq.fyi` when hosted,
  or `http://<lan-ip>:8002` locally) and the code in Jeem's **Remote** tab.
  AppsManager downloads the package directly from this server.
- **KaiOS browser:** the page detects KaiOS and shows **Install Jeem**. It
  tries `navigator.mozApps.installPackage` first. If the browser hides that
  API, it stages the JScalated System-page loader, then installs through the
  on-phone AppsManager service. The loader is carried in `window.name`; after
  opening `system.localhost`, enter the two `javascript:` commands shown on
  the page. The update manifest points at the latest
  [pdyq/Jeem](https://github.com/pdyq/Jeem) GitHub release asset. This path
  requires a KaiOS 3.x build affected by the JScalated vulnerability and still
  depends on the phone accepting the test signature.

Codes expire after three minutes by default and are **single use**: the first
complete download of the package marks the code spent, so it resolves no more,
and the package URL survives only a 60-second retry window. Uploads are capped
at 32 MiB and rate-limited to 20 per minute per client address. A package must
also stay under 64 MiB uncompressed and 2000 ZIP entries, checked from the
central directory before anything is decompressed.

Staged packages never touch the disk: they live in a capped in-memory buffer
(64 MiB total, four concurrent uploads) and are dropped when the code is spent,
expires, or the server restarts. There is no staging directory to leak and no
orphaned package URL to expire.

`--no-stage` turns staging off entirely: uploads are refused, staged package
routes 404, and the desktop page shows self-hosting instructions instead of the
uploader. `./install-launchd.sh` installs open staging with a three-minute TTL;
set `JEEM_NO_STAGE=1` for a static agent, or `JEEM_REQUIRE_TOKEN=1` to gate
uploads behind `~/.config/jeem/stage-token`.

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
./run.sh --ttl 180
./run.sh --no-sign
./run.sh --no-stage
./run.sh --stage-token "$(openssl rand -base64 24)"
./run.sh --jeem-release-url ""
```

`--base-url` sets the phone-facing address used in update manifests. Leave it
unset to let the server guess the LAN address. `--ttl` sets the code lifetime in
seconds (default 180). `--no-sign` rejects unsigned packages instead of applying
the fixture. `--no-stage` serves the page and the release without accepting
uploads. `--stage-token` (or `--stage-token-file`, or `JEEM_STAGE_TOKEN`)
requires that secret for uploads; without it, anyone who can reach the port can
stage. `--jeem-release-url` overrides the package URL baked into the KaiOS
update manifest; an empty value serves the relay's local
`releases/application.zip` instead of GitHub.

## Run on login (macOS)

Install per-user LaunchAgents so the relay and its Cloudflare Tunnel start at
login and restart if they exit:

```sh
cd server
./install-launchd.sh
./install-cloudflared.sh
```

`install-launchd.sh` installs the relay with `python3 -u`, open staging, a
three-minute TTL, and an advertised base URL of `https://jeem.pdyq.fyi`.

```sh
JEEM_NO_STAGE=1 ./install-launchd.sh       # static agent, no uploads
JEEM_REQUIRE_TOKEN=1 ./install-launchd.sh  # gate uploads behind a token
cat ~/.config/jeem/stage-token             # the token, in token mode
JEEM_TTL=600 ./install-launchd.sh          # longer code lifetime
JEEM_BASE_URL=http://192.168.1.5:8002 ./install-launchd.sh
```

In token mode the installer generates `~/.config/jeem/stage-token` (mode 600)
if it is missing and never writes the secret into the plist.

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

The `pdyq/Jeem` `v1.0.1b` release also publishes the unsigned `Jeem.zip` for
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
| `GET /api/config` | Addresses, limits, `staging`/`requires_token` flags, release info |
| `POST /api/stage` | Raw ZIP body; returns code and phone URLs — **401 without a token** when token mode is on, **403 with `--no-stage`** |
| `GET /api/apps/<code>` | Resolve a live code — **404 once used, expired, or with `--no-stage`** |
| `GET /apps/<namespace>/update.webmanifest` | Staged update manifest — **404 outside the retry window** |
| `GET /apps/<namespace>/application.zip` | Staged package; a full response burns the code — **404 outside the retry window** |
| `GET /jeem/update.webmanifest` | Jeem release manifest for KaiOS install |
| `GET /jeem/application.zip` | Jeem release package |

## Security notes

Staging is open by default: anyone who can reach the server can upload, and the
resulting code is single use with a three-minute lifetime. `--stage-token`
switches to token-gated uploads, compared in constant time. Packages stay in
memory, capped at 64 MiB total with four concurrent uploads, so there is no file
to leave behind and a restart drops everything. The server checks the ZIP central
directory before decompressing anything, rejects more than 32 MiB of upload,
64 MiB of declared expansion, 2000 entries, and unsafe member paths. Behind the
tunnel, rate limits key on `CF-Connecting-IP` when the peer is loopback, so they
apply per real client rather than per tunnel, and access logs record that address
too.

It is still a convenience service, not a trust boundary. Anyone can stage
anything, so the relay will host whatever a visitor uploads for the three-minute
window, and the signature fixture copies a public CMS container — it is **not**
authentic signing, and acceptance depends on the target firmware. If that is not
acceptable for your instance, run it with `--stage-token` and hand the token out
yourself, or with `--no-stage`.

A code can also be passed to someone who did not upload the package; that is the
delivery path the remote flow exists for. Single-use codes and the short TTL
bound how far one staged package can travel, not who the first person to enter
the code is.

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
