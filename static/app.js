const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[char]);
const normalized = (title) => title.normalize("NFKC").toLowerCase().trim().replace(/\s+/g, " ");
const storeName = (store) => store === "steam" ? "Steam" : store === "gog" ? "GOG" : "Epic Games";
const priceHour = 60 * 60 * 1000;
const priceMaxAge = 24 * priceHour;
const autoSyncAge = 6 * priceHour;
let games = [];
let prices = {};
let results = [];
let linkGame = null;
let refreshVersion = 0;
let refreshing = false;
const refreshingOffers = new Map();
let currentCountry = null;
let staleTimer = null;
let automaticPriceSync = false;

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Something went wrong.");
  return data;
}

function post(path, body) {
  return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

function notice(message, error = false) {
  $("#notice").textContent = message;
  $("#notice").className = error ? "error" : "";
}

function staleLabel(checked, now) {
  return `Stale (${Math.floor((now - checked) / priceHour)}h)`;
}

function priceMarkup(price, pending, offer) {
  const store = storeName(offer.store);
  const link = (text) => `<a class="deal" href="${escapeHtml(offer.url)}" target="_blank" rel="noopener noreferrer">${text} <span class="external">↗</span></a>`;
  const unknown = (status) => `${link(store)} <span class="price-subtle">${status}</span>`;
  const deal = (amount) => link(`<span class="price">${amount}</span> on ${store}`);
  if (pending) return unknown("Checking price…");
  if (!price) return unknown("Select Refresh prices");
  if (price.status === "error") return unknown("Couldn’t load price");
  const checked = price.checked_at ? new Date(price.checked_at) : null;
  const isStale = checked && !Number.isNaN(checked.getTime()) && Date.now() - checked.getTime() > priceMaxAge;
  const details = [
    price.refresh_error ? "Refresh failed" : "",
    isStale ? `<span class="price-stale" data-checked-at="${escapeHtml(price.checked_at)}">${staleLabel(checked.getTime(), Date.now())}</span>` : "",
  ].filter(Boolean).join(" · ");
  const meta = details ? `<span class="price-meta">${details}</span>` : "";
  if (price.status === "unavailable") return `${unknown("Price unavailable")}${meta}`;
  if (price.status === "free") return `${deal("Free")}${meta}`;
  const money = (amount) => {
    try {
      return escapeHtml(new Intl.NumberFormat("en-US", {
        style: "currency", currency: price.currency,
      }).format(amount / 100));
    } catch {
      return `${escapeHtml(price.currency)} ${(amount / 100).toFixed(2)}`;
    }
  };
  const final = money(price.final);
  const initial = money(price.initial);
  const sale = price.discount > 0 ? `<span class="original">${initial}</span><span class="discount">−${escapeHtml(price.discount)}%</span>` : "";
  return `${deal(final)}${sale}${meta}`;
}

function largestDiscount(game, currentPrices) {
  return Math.max(0, ...game.offers.map((offer) => {
    const price = currentPrices[`${game.id}:${offer.store}`];
    return price?.status === "priced" ? price.discount || 0 : 0;
  }));
}

function rankedOffers(game, currentPrices) {
  const entries = game.offers.map((offer, index) => {
    const price = currentPrices[`${game.id}:${offer.store}`];
    const priced = price?.status === "priced" && Number.isFinite(price.final) && price.final >= 0 &&
      typeof price.currency === "string" && price.currency.length > 0;
    return { offer, price, index, rank: price?.status === "free" ? 0 : priced ? 1 : 2 };
  });
  const currencies = new Set(entries.filter((entry) => entry.rank === 1)
    .map((entry) => entry.price.currency.toUpperCase()));
  return entries.sort((a, b) => a.rank - b.rank ||
    (a.rank === 1 && currencies.size === 1 ? a.price.final - b.price.final : 0) || a.index - b.index)
    .map((entry, index) => ({
      ...entry,
      lowest: index === 0 && (entry.rank === 0 || (entry.rank === 1 && currencies.size === 1)),
    }));
}

function sortedGames(list, currentPrices, mode) {
  const newestFirst = (a, b) => (b.created_at || "").localeCompare(a.created_at || "") || b.id - a.id;
  return [...list].sort((a, b) => {
    if (mode === "alphabetical") {
      return a.title.localeCompare(b.title, "en", { sensitivity: "base", numeric: true }) || newestFirst(a, b);
    }
    if (mode === "sales") return largestDiscount(b, currentPrices) - largestDiscount(a, currentPrices) || newestFirst(a, b);
    return newestFirst(a, b);
  });
}

function render() {
  $("#welcome").hidden = games.length > 0;
  $("#collection").hidden = !games.length;
  const filter = $("#filter");
  const saleOnly = $("#sale-only");
  if (!games.length) { filter.value = ""; saleOnly.checked = false; }
  const query = normalized(filter.value || "");
  const discounted = new Set(games.filter((game) => largestDiscount(game, prices) > 0));
  const visible = games.filter((game) => (!query || normalized(game.title).includes(query)) &&
    (!saleOnly.checked || discounted.has(game)));
  const total = `${games.length} ${games.length === 1 ? "game" : "games"}`;
  $("#count").textContent = query || saleOnly.checked ? `${visible.length} of ${total}` : `${total} · ${discounted.size} on sale`;
  $("#no-matches").hidden = !games.length || visible.length > 0;
  $("#games").innerHTML = sortedGames(visible, prices, $("#sort").value).map((game) => {
    const discount = largestDiscount(game, prices);
    const saleLabel = discount > 0 ? `<span class="sale-label">${escapeHtml(discount)}% off!</span>` : "";
    const ranked = rankedOffers(game, prices);
    const topOffer = ranked[0]?.offer;
    const offerLink = topOffer ? ` href="${escapeHtml(topOffer.url)}" target="_blank" rel="noopener noreferrer"` : "";
    const cover = `${/^https:\/\//.test(game.image) ? `<img src="${escapeHtml(game.image)}" alt="" loading="lazy">` : '<div class="image-placeholder">✳</div>'}${saleLabel}`;
    const coverMarkup = offerLink
      ? `<a class="cover cover-link"${offerLink}>${cover}</a>`
      : `<div class="cover">${cover}</div>`;
    const titleMarkup = offerLink
      ? `<a class="game-title-link"${offerLink}><h3>${escapeHtml(game.title)}</h3></a>`
      : `<h3>${escapeHtml(game.title)}</h3>`;
    const offers = ranked.map(({ offer, price, lowest }) => {
      const key = `${game.id}:${offer.store}`;
      const pending = refreshing || refreshingOffers.has(key);
      const checked = price?.checked_at ? new Date(price.checked_at) : null;
      const title = !pending && checked && !Number.isNaN(checked.getTime())
        ? ` title="Last checked: ${escapeHtml(checked.toLocaleString())}"` : "";
      return `<div class="offer${lowest && !pending ? " best" : ""}"${title}>${priceMarkup(price, pending, offer)}</div>`;
    }).join("");
    const busy = refreshing || game.offers.some(({ store }) => refreshingOffers.has(`${game.id}:${store}`));
    return `<article class="card">${coverMarkup}
      <details class="card-menu" name="card-actions"><summary aria-label="Actions for ${escapeHtml(game.title)}">⋯</summary><div>
        <button data-refresh-game="${game.id}" ${busy ? "disabled" : ""}>Refresh this game</button>
        ${game.offers.length < 3 ? `<button data-link="${game.id}">Link a listing</button>` : ""}
        ${game.offers.length > 1 ? game.offers.map(({ store }) => `<button data-unlink="${game.id}" data-store="${store}">Unlink ${storeName(store)} listing</button>`).join("") : ""}
        <button data-remove="${game.id}">Remove from wishlist</button></div></details>
      <div class="card-body">${titleMarkup}<div class="offers">${offers}</div></div></article>`;
  }).join("");
  schedulePriceAgeUpdate();
}

function schedulePriceAgeUpdate() {
  clearTimeout(staleTimer);
  const now = Date.now();
  let nextExpiry = Infinity;
  let nextHour = Infinity;
  let nextAutoSync = Infinity;
  if (automaticPriceSync && !refreshing) {
    for (const game of games) {
      for (const offer of game.offers) {
        const price = prices[`${game.id}:${offer.store}`];
        if (price?.refresh_error) continue;
        const checked = price?.checked_at ? Date.parse(price.checked_at) : NaN;
        if (Number.isFinite(checked)) {
          const expires = checked + autoSyncAge + 1;
          if (expires > now) nextAutoSync = Math.min(nextAutoSync, expires);
          else nextAutoSync = now;
        }
      }
    }
  }
  for (const price of Object.values(prices)) {
    if (!price?.checked_at || price.status === "error") continue;
    const checked = Date.parse(price.checked_at);
    if (!Number.isFinite(checked)) continue;
    const expires = checked + priceMaxAge + 1;
    if (expires > now) nextExpiry = Math.min(nextExpiry, expires);
    else nextHour = Math.min(nextHour, checked + (Math.floor((now - checked) / priceHour) + 1) * priceHour);
  }
  const nextUpdate = Math.min(nextExpiry, nextHour, nextAutoSync);
  staleTimer = Number.isFinite(nextUpdate) ? setTimeout(() => {
    if (!refreshing && automaticPriceSync && pricesNeedSync()) {
      refreshPrices(true);
      return;
    }
    if (Date.now() >= nextExpiry) return render();
    const currentTime = Date.now();
    document.querySelectorAll(".price-stale").forEach((label) => {
      label.textContent = staleLabel(Date.parse(label.dataset.checkedAt), currentTime);
    });
    schedulePriceAgeUpdate();
  }, Math.min(nextUpdate - now, 2147483647)) : null;
}

async function load() {
  const data = await api("/api/wishlist");
  games = data.games;
  prices = data.prices || {};
  currentCountry = data.country;
  automaticPriceSync = data.auto_sync === true;
  $("#country").value = data.country;
  $("#auto-sync").checked = automaticPriceSync;
  try {
    $("#region-name").textContent = new Intl.DisplayNames(["en"], { type: "region" }).of(data.country);
  } catch { $("#region-name").textContent = data.country; }
  render();
  if (automaticPriceSync && pricesNeedSync()) await refreshPrices(true);
}

function pricesNeedSync() {
  const now = Date.now();
  return games.some((game) => game.offers.some(({ store }) => {
    const price = prices[`${game.id}:${store}`];
    if (price?.refresh_error) return false;
    const checked = price?.checked_at;
    const checkedTime = checked ? Date.parse(checked) : NaN;
    return !Number.isFinite(checkedTime) || now - checkedTime >= autoSyncAge;
  }));
}

async function refreshPrices(automatic = false) {
  if (refreshing) return;
  const version = ++refreshVersion;
  refreshing = true;
  refreshingOffers.clear();
  render();
  $("#refresh").disabled = true;
  try {
    const data = await api(automatic ? "/api/prices?stale=21600" : "/api/prices");
    if (version !== refreshVersion) return;
    if (data.country !== currentCountry) {
      notice("Region changed in another session. Reload the page before checking prices.", true);
      return;
    }
    prices = data.prices;
    render();
    const failed = Object.values(prices).some((price) => price.status === "error" || price.refresh_error);
    if (!automatic) notice(failed ? "Some prices could not be refreshed; cached prices are shown where available."
      : `Prices checked for ${data.country} just now.`, failed);
  } catch (error) {
    if (version === refreshVersion && !automatic) notice(error.message, true);
  } finally {
    if (version === refreshVersion) {
      refreshing = false;
      $("#refresh").disabled = false;
      render();
    }
  }
}

async function refreshOffer(gameId, store) {
  const game = games.find((entry) => entry.id === gameId);
  const offer = game?.offers.find((entry) => entry.store === store);
  const key = `${gameId}:${store}`;
  if (!offer || refreshing || refreshingOffers.has(key)) return;
  const request = { version: refreshVersion, productId: offer.product_id };
  refreshingOffers.set(key, request);
  render();
  const isCurrent = () => refreshingOffers.get(key) === request && request.version === refreshVersion &&
    games.some((entry) => entry.id === gameId && entry.offers.some(
      (item) => item.store === store && item.product_id === request.productId
    ));
  const markFailed = () => {
    prices[key] = prices[key] && prices[key].status !== "error"
      ? { ...prices[key], refresh_error: true } : { status: "error" };
  };
  try {
    const data = await api(`/api/prices/${gameId}/${store}`);
    if (isCurrent()) {
      if (data.country === currentCountry) prices[key] = data.price;
      else {
        markFailed();
        notice("Region changed in another session. Reload the page before checking prices.", true);
      }
    }
  } catch {
    if (isCurrent()) markFailed();
  } finally {
    if (refreshingOffers.get(key) === request) {
      refreshingOffers.delete(key);
      render();
    }
  }
}

function openSearch(game = null) {
  linkGame = game;
  results = [];
  $("#dialog-title").textContent = game ? `Link a listing` : "Add a game";
  $("#dialog-description").textContent = game
    ? `Choose the matching store edition for “${game.title}”.`
    : "Search Steam, GOG, and Epic Games. Exact title matches are linked automatically; you can also link editions manually.";
  $("#search-input").value = game ? game.title : "";
  $("#results").innerHTML = "";
  $("#search-status").textContent = "";
  $("#search-dialog").showModal();
  $("#search-input").focus();
  if (game) $("#search-form").requestSubmit();
}

$("#open-search").addEventListener("click", () => openSearch());
$("#collection-search").addEventListener("click", () => openSearch());
$("#filter").addEventListener("input", render);
$("#sale-only").addEventListener("change", render);
$("#clear-filter").addEventListener("click", () => {
  $("#filter").value = "";
  $("#sale-only").checked = false;
  render();
  $("#filter").focus();
});
$("#close-search").addEventListener("click", () => $("#search-dialog").close());
$("#refresh").addEventListener("click", () => refreshPrices(false));
try {
  if (localStorage.getItem("wishlist-layout") === "list") $("#view-list").checked = true;
} catch {}
$(".view-switch").addEventListener("change", (event) => {
  try { localStorage.setItem("wishlist-layout", event.target.value); } catch {}
});
try {
  const savedSort = localStorage.getItem("wishlist-sort");
  if (["date", "sales", "alphabetical"].includes(savedSort)) $("#sort").value = savedSort;
} catch {}
$("#sort").addEventListener("change", () => {
  try { localStorage.setItem("wishlist-sort", $("#sort").value); } catch {}
  render();
});

function updateImportStore() {
  const steam = $("#import-store").value === "steam";
  $("#import-steam").hidden = !steam;
  $("#import-gog").hidden = steam;
  $("#import-status").textContent = "";
}

function openImport() {
  updateImportStore();
  $("#import-dialog").showModal();
}
$("#open-import").addEventListener("click", openImport);
$("#collection-import").addEventListener("click", openImport);
$("#close-import").addEventListener("click", () => {
  $("#gog-source").value = "";
  $("#import-dialog").close();
});
$("#import-dialog").addEventListener("close", () => { $("#gog-source").value = ""; });
$("#import-store").addEventListener("change", updateImportStore);
$("#import-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const store = $("#import-store").value;
  const source = $(store === "steam" ? "#steam-source" : "#gog-source").value.trim();
  if (!source) {
    $("#import-status").textContent = "Enter your wishlist details first.";
    return;
  }
  $("#import-submit").disabled = true;
  $("#import-status").textContent = "Importing wishlist… This may take a while.";
  try {
    const result = await post("/api/import", { store, source });
    $("#gog-source").value = "";
    const summary = `Added ${result.added}, linked ${result.linked} existing games, found ${result.store_linked} matching store listings, already present ${result.skipped}, unavailable ${result.failed}.` +
      (result.covers_updated ? ` Updated ${result.covers_updated} GOG covers.` : "") +
      (result.cover_failed ? ` ${result.cover_failed} GOG covers could not be checked; re-import to retry.` : "") +
      (result.match_failed ? ` ${result.match_failed} store searches failed; re-import to retry.` : "") +
      (result.ambiguous_empty ? " Steam returned no items: the wishlist may be empty or private." : "");
    $("#import-status").textContent = summary;
    await load();
    notice(summary, result.failed > 0 || result.cover_failed > 0 || result.match_failed > 0 || result.ambiguous_empty);
  } catch (error) {
    $("#import-status").textContent = error.message;
  } finally {
    $("#import-submit").disabled = false;
  }
});

$("#country-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const previousCountry = currentCountry;
    const settings = await post("/api/settings", {
      country: $("#country").value,
      auto_sync: $("#auto-sync").checked,
    });
    if (settings.country !== previousCountry) {
      ++refreshVersion;
      refreshing = false;
      refreshingOffers.clear();
      $("#refresh").disabled = false;
      prices = {};
      notice("Region changed. Select Refresh prices to check prices.");
    }
    await load();
    $("#region").open = false;
  } catch (error) { notice(error.message, true); }
});

$("#search-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#search-status").textContent = "Searching all stores…";
  $("#results").innerHTML = "";
  try {
    const data = await api(`/api/search?q=${encodeURIComponent($("#search-input").value.trim())}`);
    results = linkGame ? data.results.filter((item) => !linkGame.offers.some((offer) => offer.store === item.store)) : data.results;
    $("#search-status").textContent = data.errors.length
      ? `Couldn’t search ${data.errors.map(storeName).join(" and ")}. Please try again.`
      : results.length ? `${results.length} results` : "No results found. Try another search.";
    $("#results").innerHTML = results.map((item, index) => `<div class="result">
      ${/^https:\/\//.test(item.image) ? `<img src="${escapeHtml(item.image)}" alt="">` : '<div class="result-placeholder">✳</div>'}
      <div><strong>${escapeHtml(item.title)}</strong><small>${storeName(item.store)}</small></div>
      <button class="small-button" data-result="${index}">${linkGame ? "Link" : "Add"} ＋</button></div>`).join("");
  } catch (error) { $("#search-status").textContent = error.message; }
});

$("#results").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-result]");
  if (!button) return;
  button.disabled = true;
  const item = results[Number(button.dataset.result)];
  try {
    let warning = "";
    if (linkGame) {
      await post(`/api/games/${linkGame.id}/offers`, item);
    } else {
      const created = await post("/api/games", item);
      const matches = results.filter((candidate) => candidate.store !== item.store && normalized(candidate.title) === normalized(item.title));
      if (matches.length === 1) {
        try {
          await post(`/api/games/${created.id}/offers`, matches[0]);
        }
        catch (error) { warning = `Game added, but the matching listing could not be linked: ${error.message}`; }
      }
    }
    $("#search-dialog").close();
    await load();
    if (warning) notice(warning, true);
  } catch (error) {
    $("#search-status").textContent = error.message;
    button.disabled = false;
  }
});

$("body").addEventListener("click", (event) => {
  const open = $(".card-menu[open]");
  if (open && !open.contains(event.target)) open.open = false;
});
$("body").addEventListener("keydown", (event) => {
  const open = event.target.closest(".card-menu[open]");
  if (event.key === "Escape" && open) {
    open.open = false;
    open.querySelector("summary").focus();
  }
});

$("#games").addEventListener("click", async (event) => {
  const menu = event.target.closest(".card-menu");
  if (menu && event.target.closest("button")) menu.open = false;
  const refresh = event.target.closest("[data-refresh-game]");
  if (refresh) {
    const game = games.find((entry) => entry.id === Number(refresh.dataset.refreshGame));
    if (game) await Promise.all(game.offers.map(({ store }) => refreshOffer(game.id, store)));
    return;
  }
  const remove = event.target.closest("[data-remove]");
  const link = event.target.closest("[data-link]");
  const unlink = event.target.closest("[data-unlink]");
  if (link) return openSearch(games.find((game) => game.id === Number(link.dataset.link)));
  if (!remove && !unlink) return;
  const game = games.find((entry) => entry.id === Number((remove || unlink).dataset[remove ? "remove" : "unlink"]));
  if (remove && !confirm(`Remove “${game.title}” from your wishlist?`)) return;
  try {
    await api(remove ? `/api/games/${game.id}` : `/api/games/${game.id}/offers/${unlink.dataset.store}`, { method: "DELETE" });
    if (refreshing) {
      ++refreshVersion;
      refreshing = false;
      $("#refresh").disabled = false;
      notice("Wishlist changed. Select Refresh prices to check prices.");
    }
    if (unlink) {
      delete prices[`${game.id}:${unlink.dataset.store}`];
      refreshingOffers.delete(`${game.id}:${unlink.dataset.store}`);
    } else for (const offer of game.offers) {
      delete prices[`${game.id}:${offer.store}`];
      refreshingOffers.delete(`${game.id}:${offer.store}`);
    }
    await load();
  } catch (error) { notice(error.message, true); }
});

load().catch((error) => notice(error.message, true));
