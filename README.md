# Checkpoint

A personal, local game wishlist for Steam, GOG, and Epic Games. Search for games, add them to your list, and see current prices and discounts for a selected country.

## Run

Requires Python 3.9 or newer; no packages or API keys are needed.

```sh
python3 app.py
```

Open <http://localhost:8000>. Stop the server with Ctrl+C. Your wishlist and country setting are stored in `wishlist.db` next to the app. Back up this file to keep your data. Set `WISHLIST_DB` to use a different database path, or `PORT` to change the listening port. The server listens only on localhost and is intended for personal use, not public deployment.

## Using the wishlist

- Open **Prices for…**, enter a two-letter country code such as `US` or `DE`, and select **Save**. Steam, GOG, and Epic Games determine the currency and availability; the country code is not a currency conversion.
- Search for a game and select **Add**. When the search returns one exact title match on another store, it is linked automatically. Use a card’s **⋯** menu to link a listing manually, unlink an incorrect match, or remove the game.
- Select **Import wishlist** to import Steam or GOG. Steam requires a public wishlist and a 17-digit SteamID64 or Steam Community profile URL (numeric or custom); an empty response can also mean the wishlist is private. For GOG, sign in in your browser, open <https://embed.gog.com/user/wishlist.json>, and copy the entire response into the import dialog. If the page returns an error, check that you are signed in to GOG. The pasted response is not saved; imported games and listings are stored in the local database.
- Import skips listings already present, links a unique exact title match to an existing game, and searches the other stores for unique exact title matches. Re-import to find missing store listings, update older GOG background images to covers, or retry failed searches. Check linked editions; ambiguous matches remain separate. Unavailable listings are counted rather than silently discarded. Imports never remove games.
- Prices are fetched only when you select **Refresh prices** or choose **Refresh this game** in a card’s menu. The latter checks only that game’s linked stores. The last result and check time are cached in `wishlist.db` per region and survive restarts. Results older than 24 hours are marked stale. A failed refresh keeps the last result and marks the failure. Adding listings or changing region does not refresh them. Follow the store link to confirm the final price and availability.
- Automatic price sync is opt-in under **Prices for…**. When enabled, open wishlist pages refresh missing or 6-hour-old prices; the setting is stored locally and is applied while the page remains open.
- Each game's listings show free offers first, then priced offers in ascending order when their currencies match. Mixed-currency priced offers keep their original order; listings without a price appear last.
- Filter saved games by title and/or **On sale**, or sort by **Biggest discount** (default), **Date added** (newest first), or **Alphabetical** (A–Z). The sort selection is remembered in your browser. Discounts use the highest known percentage across linked stores, with newest first for ties.

The app uses public, undocumented store endpoints; they can change, rate-limit requests, or return different availability based on region. Requests are limited to three concurrent connections per store per app process; this does not guarantee avoidance of rate limits. Steam, GOG, and Epic Games may use different currencies. Epic Games wishlist import is not available because the store does not expose a supported public wishlist import endpoint. Prices are formatted consistently without converting currencies or claiming one store is cheaper. Country codes are checked for format, not whether a store supports that region.

Notifications are not included.

## Tests

```sh
python3 -m unittest discover -s tests
node --test tests/test_prices.js
```
