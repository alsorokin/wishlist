# Checkpoint

A private game wishlist for Steam, GOG, and Epic Games. Run it locally without signing in or host it for multiple users behind HTTPS. Each profile has its own wishlist, store groupings, country and sync preference. Store products and prices for the same region are shared.

## Run

Use [uv](https://docs.astral.sh/uv/) with Python 3.11+ and Node.js 24+ with npm. From the repository root, build the Vue UI once, then start FastAPI:

```sh
(cd frontend && npm ci && npm run build)
uv run --directory backend python -m app
```

Open <http://localhost:8000>. For subsequent starts, just run the second command. Stop with Ctrl+C. Rebuild after UI changes. For development, also run `cd frontend && npm run dev` and open <http://localhost:5173>; Vite proxies `/api` to port 8000.

The default database is `checkpoint.db` in the repository root. Set `WISHLIST_DB` to an absolute path to override it, or `PORT` to change the local port. Local mode binds only to loopback and has **no authentication**. Do not expose it via a proxy. A database with accounts cannot start in local mode.

## Upgrading and backups

Stop the old app first. If `wishlist.db` exists and `checkpoint.db` does not, the first default start imports the legacy database into a new file. The old file is never overwritten. Only the new file receives subsequent changes. For custom paths use:

```sh
cd backend
WISHLIST_DB=/absolute/new.db uv run python -m app migrate /absolute/legacy.db
```

The target must not exist. Subsequent schema upgrades run through Alembic at startup. Before upgrading, make a consistent backup with `(cd backend && uv run python -m app backup /absolute/backup.db)` using a fresh destination. To restore, stop the app, keep the current database and any sidecars together elsewhere, and copy the backup into place. Protect backups like the live database: they may contain accounts and login sessions.

## Self-hosting on Debian 13 with systemd

For a small amd64 server with Python 3.13 and existing Caddy, run `./deploy/package-debian.sh` on the development machine. It builds the UI, bundles the locked production wheels and prints a checksum for `dist/checkpoint.tar.gz`. Transfer this archive separately from any database backup and verify its checksum on the server. No server-side npm, uv or Docker installation is required.

Extract each release to a new root-owned directory under `/srv/checkpoint/releases/`. Point `/srv/checkpoint/current` at the active release. Install the bundled `checkpoint.service` in `/etc/systemd/system/` and set `CHECKPOINT_ORIGIN=https://games.example.com` in `/etc/checkpoint.env`, using the actual public origin. The service runs as the dedicated `checkpoint` system user and group and only listens on `127.0.0.1:8000`. Use the Caddy site below.

For first setup, create `/var/lib/checkpoint` owned by `checkpoint:checkpoint` with mode `0700`. To import local data, install a snapshot as `checkpoint.db` there with the same owner and mode `0600` **before** creating the first account. Run these commands from `/srv/checkpoint/current/backend`:

```sh
sudo -u checkpoint env PYTHONPATH=/srv/checkpoint/current/packages WISHLIST_DB=/var/lib/checkpoint/checkpoint.db /usr/bin/python3 -Bs -m app create-user owner --claim-local
sudo systemctl daemon-reload
sudo systemctl enable --now checkpoint
```

Omit `--claim-local` for subsequent users. Before updates, use the same `sudo -u checkpoint env ... /usr/bin/python3 -Bs -m app` prefix with `backup /var/lib/checkpoint/backup.db` instead of `create-user ...`, selecting a fresh filename. Keep a protected copy off-server. Switch the release symlink, restart only `checkpoint`, and check `/api/session` over HTTPS. Keep the previous release and matching database backup for rollback.

## Alternative: Docker Compose with existing Caddy

On the server, install Docker with Compose. From the project root as a non-root user, create a private `data/` directory (`mkdir -m 700 data`). To bring over the local profile, copy a **backup of the new database** to `data/checkpoint.db` before starting anything. Make sure the directory and file belong to the account running the app. Create `.env` with the public HTTPS origin (no trailing slash) and the numeric values of `id -u` and `id -g`:

```ini
CHECKPOINT_ORIGIN=https://games.example.com
CHECKPOINT_UID=1000
CHECKPOINT_GID=1000
CHECKPOINT_PORT=8000
```

```sh
docker compose build
docker compose run --rm checkpoint create-user owner --claim-local
docker compose up -d
```

The first command to create an account explicitly binds the original profile to `owner`. Passwords are prompted interactively (12–512 characters). There is no public registration. Provision additional private profiles with `docker compose run --rm checkpoint create-user anothername` **without** `--claim-local`. Sessions expire after seven days. Use `docker compose exec checkpoint python -m app backup /data/backup.db` for a snapshot and store it off the server.

Compose publishes only to the server's loopback interface. Add a site to the existing Caddyfile, substituting your host and port, then validate and reload Caddy:

```caddyfile
games.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Keep Caddy's default Host forwarding. Use one app process and a local filesystem for SQLite. Do not run a second local-mode instance against the hosted database.

## Using the wishlist

- Open **Prices for…**, enter a two-letter country code such as `US` or `DE`, and select **Save**. Steam, GOG, and Epic Games determine the currency and availability; the country code is not a currency conversion.
- Search for a game and select **Add**. When the search returns one exact title match on another store, it is linked automatically. Use a card’s **⋯** menu to link a listing manually, unlink an incorrect match, or remove the game.
- Select **Import wishlist** to import Steam or GOG. Steam requires a public wishlist and a 17-digit SteamID64 or Steam Community profile URL (numeric or custom); an empty response can also mean the wishlist is private. For GOG, sign in in your browser, open <https://embed.gog.com/user/wishlist.json>, and copy the entire response into the import dialog. If the page returns an error, check that you are signed in to GOG. The pasted response is not saved; imported games and listings are stored in the local database.
- Import skips listings already present, links a unique exact title match to an existing game, and searches the other stores for unique exact title matches. Re-import to find missing store listings, update older GOG background images to covers, or retry failed searches. Check linked editions; ambiguous matches remain separate. Unavailable listings are counted rather than silently discarded. Imports never remove games.
- Prices are fetched only when you select **Refresh prices** or choose **Refresh this game** in a card’s menu. The latter checks only that game’s linked stores. The last result and check time are cached in `wishlist.db` per region and survive restarts. Results older than 24 hours are marked stale. A failed refresh keeps the last result and marks the failure. Adding listings or changing region does not refresh them. Follow the store link to confirm the final price and availability.
- Automatic price sync is opt-in under **Prices for…**. When enabled, open wishlist pages refresh missing or 6-hour-old prices. In hosted mode, the server also checks for due prices every five minutes even when the browser is closed.
- Each game's listings show free offers first, then priced offers in ascending order when their currencies match. Mixed-currency priced offers keep their original order; listings without a price appear last.
- Filter saved games by title and/or **On sale**, or sort by **Biggest discount** (default), **Date added** (newest first), or **Alphabetical** (A–Z). The sort selection is remembered in your browser. Discounts use the highest known percentage across linked stores, with newest first for ties.

The app uses public, undocumented store endpoints; they can change, rate-limit requests, or return different availability based on region. Requests are limited to three concurrent connections per store per app process; this does not guarantee avoidance of rate limits. Steam, GOG, and Epic Games may use different currencies. Epic Games wishlist import is not available because the store does not expose a supported public wishlist import endpoint. Prices are formatted consistently without converting currencies or claiming one store is cheaper. Country codes are checked for format, not whether a store supports that region.

Notifications are not included.

## Tests

```sh
(cd backend && uv run --locked pytest)
(cd frontend && npm test && npm run test:e2e)
```

The browser suite uses system Chromium, `CHROMIUM_PATH`, or a Playwright Chromium installation. After changing the FastAPI contract, regenerate the checked-in TypeScript definitions with `(cd frontend && npm run types)`.
