# Running CrossStitched on a server

CrossStitched is one small web app with one SQLite file. A VPS with 1 GB of RAM is
plenty. These steps put it behind HTTPS with [Caddy](https://caddyserver.com), which gets
and renews certificates by itself.

> **It has no login.** Anyone who can reach it can see and change your patterns and
> inventory. Either keep it private (see the end of this guide) or add a password in Caddy.

## 1. Run the container

On the server, with Docker installed and this repository cloned:

```bash
docker build -t crossstitched .
docker run -d --name crossstitched --restart unless-stopped \
  -p 127.0.0.1:8000:8000 -v crossstitched-data:/data crossstitched
```

`-p 127.0.0.1:8000:8000` keeps the app off the public internet; only Caddy talks to it.
Your patterns, inventory and settings live in the `crossstitched-data` volume, in
`/data/crossstitched.db`, and survive rebuilds.

If Docker Hub refuses the build with "too many requests", build from another copy of the
same official image:

```bash
docker build --build-arg PYTHON_IMAGE=public.ecr.aws/docker/library/python:3.12-slim-bookworm \
  -t crossstitched .
```

Check it: `curl http://127.0.0.1:8000/health` should print `{"status":"ok",...}`.

## 2. HTTPS with Caddy

Point a domain (say `stitch.example.com`) at the server, install Caddy, and put this in
`/etc/caddy/Caddyfile`:

```caddyfile
stitch.example.com {
	# A password prompt. Make the hash with: caddy hash-password
	basic_auth {
		stitcher $2a$14$replace-with-your-hash
	}
	request_body {
		max_size 30MB
	}
	reverse_proxy 127.0.0.1:8000
}
```

Then `sudo systemctl reload caddy`. The 30 MB limit leaves room for 25 MB photos.

## 3. Updating

```bash
git pull
docker build -t crossstitched .
docker rm -f crossstitched
docker run -d --name crossstitched --restart unless-stopped \
  -p 127.0.0.1:8000:8000 -v crossstitched-data:/data crossstitched
```

The database upgrades itself on start.

## 4. Backups

The database is one file. While the app is running, copy it safely with SQLite's own
backup:

```bash
docker exec crossstitched python -c "import sqlite3; s=sqlite3.connect('/data/crossstitched.db'); d=sqlite3.connect('/data/backup.db'); s.backup(d)"
docker cp crossstitched:/data/backup.db ./crossstitched-$(date +%F).db
```

Every pattern can also be downloaded as a `.stitch.json` file from its page.

## Keeping it private instead

If only you use it, you may not need a public address at all: run it on your own computer
(see the README), or reach the server over a private network such as Tailscale and skip
Caddy.
