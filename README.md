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

Omit `--claim-local` for subsequent users.

### Updating an existing installation

From the development machine, use your SSH alias or `user@host`:

```sh
./deploy/update.sh YOUR_SERVER
```

Set `CHECKPOINT_HOST` in your shell to omit the argument. The script packages the current working tree, uploads it over SSH, verifies the checksum, backs up the server database, atomically switches the release symlink, restarts only `checkpoint` and checks `/api/session` over HTTPS. It may prompt for sudo on the server. It does not update the systemd unit or Caddy configuration.

Keep a protected copy of the timestamped backup off-server. If startup fails, check `sudo journalctl -u checkpoint -n 50`. The script prints the previous release and backup paths; rollback is manual because the new release may already have migrated the database. Stop Checkpoint before restoring the matching database and release together.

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

## Importing owned games

Open **Library → Import**. Pick a store and paste one title per line, or choose an export:

- **Steam:** paste the JSON response from [GetOwnedGames](https://partner.steamgames.com/doc/webapi/IPlayerService#GetOwnedGames) with `include_appinfo` enabled. Checkpoint does not make this authenticated request. Paste only the response, never a URL or API key.
- **GOG:** sign in on GOG and open [owned games](https://embed.gog.com/user/data/games). Paste the JSON with the `owned` array. Checkpoint looks up the IDs in GOG's public catalog and imports games and packs. Each pack stays a single product. Select **Include DLC** to add downloadable content too. Skipped DLC is counted separately from unresolved products. Re-importing with the option off never removes existing DLC.
- **Epic Games:** if you use [Legendary](https://github.com/derrod/legendary), paste the output of `legendary list-games --csv` including the header. Rows marked as DLC are skipped. This is not a purchase-history import.

Imports are private, additive and potentially incomplete. There is no automatic library sync. Repeated manual titles are deduplicated per store, ignoring case and differences in spacing. Exports stay separate from manual titles. Never paste store credentials. The limits are 10,000 games, 524,288 characters and 1 MiB per request.

**Review** shows exact title suggestions, including multiple editions. Confirming adds an ownership label, not a price listing. Matching Steam or GOG product IDs take precedence automatically; Epic app names are not offer IDs. Use **Manage** to match different titles, combine library games, separate sources or remove incorrect ownership. You can undo confirmations and dismissals. Deleting a wishlist entry leaves the library intact.

## Tests

```sh
(cd backend && uv run --locked pytest)
(cd frontend && npm test && npm run test:e2e)
```

The browser suite uses system Chromium, `CHROMIUM_PATH`, or a Playwright Chromium installation. After changing the FastAPI contract, regenerate the checked-in TypeScript definitions with `(cd frontend && npm run types)`.
