# Checkpoint: library import handoff

**Status (2026-12-24): implemented locally, not deployed.** See the README for import instructions. Preserve `0002` for databases that ran the draft; `0003` upgrades its decisions and claims. Back up before deploying. No source below establishes completeness, so there is deliberately no replace or clear-on-import operation.

## What the user wants

Import games already owned on **Steam, GOG and Epic Games**. Show which stores the user owns each game on, including when they add it to their wishlist later. This is distinct from importing a store's *wishlist* or linking offers for price comparison.

### Agreed decisions from the interview

- **Library and wishlist are independent.** Give the library its own view, including games not on the wishlist. Importing ownership never adds, hides or removes wishlist entries. Show per-store ownership on wishlist cards. Deleting a wishlist entry removes its associations, not the owned games.
- **Manual initiation only.** No background library sync. Don't collect or store store passwords, cookies, API keys or access tokens. Prefer credential-free sources or user-supplied exports. Checkpoint's own account login is unrelated.
- **Fallback for every store:** select a store and paste one title per line. Deduplicate normalized titles within that profile, store and manual source, including re-imports. Label these as self-reported, potentially incomplete claims. Never invent product IDs. Manual imports are additive.
- **Replacement requires a demonstrably complete snapshot.** Replace only the corresponding profile/store/source claims. Never remove ownership based on failed, partial, ambiguous or malformed data. Require explicit confirmation before a valid empty snapshot clears that source. An empty response alone is not evidence of completeness.
- **Keep source evidence separate.** A manual title and a store record with the same name stay separate until explicitly reconciled. After reconciliation show one owned game but retain both claims. If a later complete snapshot removes the store claim, the manual claim survives. Allow users to remove incorrect ownership; a later import can restore it.
- **Automatic match only by identity:** a verified `(store, product_id)` already linked to a wishlist entry establishes ownership directly. A title alone does not, even if unique.
- **Review other matches later.** Save ownership without blocking on review. Suggest only exact normalized titles, including ambiguous choices. No fuzzy or edition guesses. Allow manual selection even when titles differ. Pending suggestions do not mark ownership. Dismissals persist across re-imports while both records exist.
- **Confirmation affects ownership only.** Never add or edit price listings as a side effect. Allow undoing confirmed matches. One owned record can match at most one wishlist entry; one wishlist entry can have multiple owned records. All decisions are private to the profile.

Example: a Steam wishlist entry and a pasted GOG title with the same name produce a suggestion. Confirming it shows “Owned on GOG” without adding a GOG price link. Removing the Steam wishlist entry leaves the GOG game in the library.

## Store adapters and limitations

Exports are supplied by the user, not authenticated proof of ownership. Store credentials never go to Checkpoint. The adapters use sanitized fixtures, not live account data.

| Store | Evidence and limitations |
| --- | --- |
| Steam | Valve's [GetOwnedGames](https://partner.steamgames.com/doc/webapi/IPlayerService#GetOwnedGames) requires a Web API key. Visibility, private games and free-game inclusion affect coverage. The old [community XML](https://partner.steamgames.com/documentation/community_data) route is deprecated. A public wishlist URL is not an owned-games export. |
| GOG | [user/data/games](https://embed.gog.com/user/data/games) redirects anonymous requests to sign-in. The adapter accepts the [documented third-party `owned` array](https://github.com/Thraka/SadLogic.GoGDownloader/blob/main/gogapi.md). Public bulk ID-to-title lookup verified; signed-in browser access and coverage not independently verified. This is not the `wishlist.json` flow. |
| Epic | [Ecom](https://dev.epicgames.com/docs/en-US/web-api-ref/ecom-web-apis) requires authentication and developer configuration. No general credential-free, complete library export was confirmed. Orders can include refunds or gifts and omit redeemed codes. Don't equate purchase history with current ownership or assume entitlement IDs equal catalog offer IDs. |

Steam accepts an existing GetOwnedGames response with app names. Epic accepts [Legendary's CSV](https://github.com/derrod/legendary/blob/master/legendary/cli.py) and skips DLC rows. Legendary app names deduplicate that source only, never establish offer identity.

## Current implementation and constraints

- **Backend:** FastAPI, SQLAlchemy, Alembic and SQLite under `backend/`. `backend/app/models.py` defines private library records, claims and decisions. `library_import.py` handles parsing and additive writes; `library.py` handles associations. One private wishlist per profile; no global canonical game grouping.
- **Isolation:** use the existing `User` dependency in `backend/app/api.py` (`auth.profile`), never a profile ID supplied by the browser. Local mode uses the original profile; hosted mode requires a session. Follow the composite foreign key pattern for same-profile associations. Shared catalog data must never expose who owns a product.
- **Existing behavior to preserve:** `POST /api/import` and `backend/app/imports.py` are for Steam/GOG *wishlists*. Their automatic title linking is deliberately different. Reuse `stores.normalized_title` (NFKC, lowercase, collapse whitespace), not the wishlist matching policy. `wishlist.snapshot` builds cards. Library-only games must not enter automatic price refresh.
- **Frontend:** Vue 3, TypeScript and Vite under `frontend/`. See `App.vue`, `Wishlist.vue`, `GameCard.vue`, `ImportDialog.vue`, `useWishlist.ts` and `api.ts` in `frontend/src/`. Update backend response schemas and regenerate `schema.d.ts` with `npm run types`; don't hand-edit it.
- **Deployment:** single process under systemd behind Caddy on a small Debian 13 host shared with poqr. Checkpoint has a 384 MiB memory limit and 50% CPU quota. Bound payloads and concurrency, avoid per-title searches across every store, and keep network calls outside SQLite write transactions. See `backend/app/main.py` for request limits and `README.md` for deployment and backups. Never test migrations against the live database.

## Release choices

- Multiple accounts contribute to the same additive set per profile/store/source. Before any future replacement, establish account identity, a verifiable completeness contract and explicit empty-snapshot confirmation.
- Manual titles are user-defined. Steam uses the supplied games list; GOG imports games and packs by ID and optionally DLC. Excluded DLC is reported separately from missing or unsupported products. No edition guessing.
- A direct identity takes precedence over a confirmation until the listing is unlinked. Merging conflicting matches is rejected. If later listings produce multiple direct targets, ownership is paused for that record until the games are separated or the listings corrected.
- Review decisions are reversible per pair. Combining keeps both sources; separating moves one claim to a new record without copying the original record's decisions.

**Regression priorities:** two profiles sharing a product but not ownership or matches; duplicate and ambiguous titles; import before wishlist add; confirmation without price-link changes; deletion and undo; persistent dismissals; reconciled claims surviving source removal; failed/partial/empty snapshots; existing wishlist imports and price refresh unchanged.

```sh
(cd backend && uv run --locked pytest)
(cd frontend && npm run types && npm run build && npm test && npm run test:e2e)
```
