const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");

const elements = new Map();
const context = vm.createContext({
  setTimeout: () => 1,
  clearTimeout: () => {},
  document: {
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, {
        listeners: {},
        addEventListener(event, listener) { this.listeners[event] = listener; },
      });
      return elements.get(selector);
    },
  },
  fetch: async (path) => ({
    ok: true,
    json: async () => path === "/api/wishlist"
      ? { games: [], country: "US" }
      : { prices: {}, country: "US" },
  }),
});
vm.runInContext(fs.readFileSync("static/app.js", "utf8"), context);

function markup(price) {
  context.testPrice = price;
  return vm.runInContext('priceMarkup(testPrice, false, {store:"steam", url:""})', context);
}

test("formats sale prices consistently regardless of store-provided formatting", () => {
  const base = { status: "priced", currency: "USD", initial: 3349, final: 1339, discount: 60 };
  const steam = markup({ ...base, final_formatted: "$13.39 USD", initial_formatted: "$33.49" });
  const gog = markup(base);
  assert.equal(steam, gog);
  assert.match(steam, /class="price">\$13\.39</);
  assert.match(steam, /class="original">\$33\.49</);
  assert.doesNotMatch(steam, /USD/);
});

test("keeps other currencies and handles currencies without fractional units", () => {
  assert.match(markup({ status: "priced", currency: "EUR", initial: 299, final: 299, discount: 0 }), /€2\.99/);
  assert.match(markup({ status: "priced", currency: "JPY", initial: 30200, final: 30200, discount: 0 }), /¥302/);
  assert.match(markup({ status: "priced", currency: "CAD", initial: 299, final: 299, discount: 0 }), /CA\$2\.99/);
});

test("automatic sync detects missing and 6-hour-old prices", () => {
  vm.runInContext(`
    games = [
      { id: 1, offers: [{ store: "steam" }] },
      { id: 2, offers: [{ store: "gog" }] }
    ];
  `, context);
  const now = Date.parse("2026-12-22T12:00:00Z");
  context.testNow = now;
  vm.runInContext("var originalNow = Date.now; Date.now = () => testNow", context);
  try {
    vm.runInContext('prices = {"1:steam": { checked_at: new Date(testNow - 6 * 3600000).toISOString() }}', context);
    assert.equal(vm.runInContext("pricesNeedSync()", context), true);
    vm.runInContext('prices = {"1:steam": { checked_at: new Date(testNow - 6 * 3600000 + 1).toISOString() }, "2:gog": { checked_at: new Date(testNow).toISOString() }}', context);
    assert.equal(vm.runInContext("pricesNeedSync()", context), false);
  } finally {
    vm.runInContext("Date.now = originalNow", context);
  }
});

test("warns only when a checked price is more than 24 hours old", () => {
  const now = Date.parse("2026-12-22T12:00:00Z");
  context.testNow = now;
  vm.runInContext("var originalNow = Date.now; Date.now = () => testNow", context);
  try {
    for (const [age, stale] of [[86400000 - 1, false], [86400000, false], [86400001, true]]) {
      const checked_at = new Date(now - age).toISOString();
      assert.equal(markup({ status: "free", checked_at }).includes("Stale (24h)"), stale);
    }
    assert.doesNotMatch(markup({ status: "free", checked_at: "invalid" }), /Stale/);
    assert.doesNotMatch(markup({ status: "free" }), /Stale/);
    assert.match(markup({ status: "free", checked_at: new Date(now - 27.5 * 3600000).toISOString() }), /Stale \(27h\)/);
    assert.match(markup({ status: "unavailable", checked_at: new Date(now - 86400001).toISOString(),
                          refresh_error: true }), /Refresh failed.*Stale/);
  } finally {
    vm.runInContext("Date.now = originalNow", context);
  }
});

function sortedIds(list, currentPrices, mode) {
  context.sortList = list;
  context.sortPrices = currentPrices;
  context.sortMode = mode;
  return Array.from(vm.runInContext("sortedGames(sortList, sortPrices, sortMode).map(game => game.id)", context));
}

function offerOrder(offers, currentPrices) {
  context.testOffers = offers;
  context.testOfferPrices = currentPrices;
  return Array.from(vm.runInContext(
    "rankedOffers({ id: 1, offers: testOffers }, testOfferPrices).map(entry => entry.offer.store)", context
  ));
}

test("sorts listings by final price, with free first and unknown prices last", () => {
  const offers = ["steam", "gog", "epic", "other", "missing"].map((store) => ({ store }));
  const currentPrices = {
    "1:steam": { status: "priced", currency: "USD", final: 1200 },
    "1:gog": { status: "priced", currency: "USD", final: 299 },
    "1:epic": { status: "free" },
    "1:other": { status: "unavailable" },
  };
  assert.deepEqual(offerOrder(offers, currentPrices), ["epic", "gog", "steam", "other", "missing"]);
  assert.deepEqual(offers.map((offer) => offer.store), ["steam", "gog", "epic", "other", "missing"]);
  currentPrices["1:steam"].final = 299;
  assert.deepEqual(offerOrder(offers, currentPrices), ["epic", "steam", "gog", "other", "missing"]);
});

test("keeps priced listings in their original order when currencies differ", () => {
  const offers = ["steam", "gog", "epic"].map((store) => ({ store }));
  const currentPrices = {
    "1:steam": { status: "priced", currency: "USD", final: 1000 },
    "1:gog": { status: "priced", currency: "EUR", final: 100 },
    "1:epic": { status: "priced", currency: "USD", final: 50 },
  };
  assert.deepEqual(offerOrder(offers, currentPrices), ["steam", "gog", "epic"]);
  assert.equal(vm.runInContext("rankedOffers({ id: 1, offers: testOffers }, testOfferPrices).some(entry => entry.lowest)", context), false);
  currentPrices["1:gog"] = { status: "error" };
  assert.deepEqual(offerOrder(offers, currentPrices), ["epic", "steam", "gog"]);
});

test("links cover and title to the top-ranked store", () => {
  vm.runInContext(`
    games = [{
      id: 1,
      title: "Game",
      image: "https://cdn.example.com/game.jpg",
      offers: [
        { store: "steam", url: "https://store.example.com/steam" },
        { store: "gog", url: "https://store.example.com/gog" }
      ]
    }];
    prices = {
      "1:steam": { status: "priced", currency: "USD", final: 2000, initial: 2000, discount: 0 },
      "1:gog": { status: "free" }
    };
  `, context);
  vm.runInContext("render()", context);
  const html = elements.get("#games").innerHTML;
  assert.match(html, /<a class="cover cover-link" href="https:\/\/store\.example\.com\/gog"/);
  assert.match(html, /<a class="game-title-link" href="https:\/\/store\.example\.com\/gog"[^>]*><h3>Game<\/h3>/);
});

test("date added sorts newest first with an ID tie-breaker without mutating the list", () => {
  const list = [
    { id: 3, created_at: "2026-12-17 10:00:00" },
    { id: 1, created_at: "2026-12-18 10:00:00" },
    { id: 2, created_at: "2026-12-18 10:00:00" },
  ];
  assert.deepEqual(sortedIds(list, {}, "date"), [2, 1, 3]);
  assert.deepEqual(list.map((game) => game.id), [3, 1, 2]);
});

test("alphabetical sorting ignores case and orders numbered titles naturally", () => {
  const list = [
    { id: 1, title: "witcher 10" }, { id: 2, title: "Witcher 2" }, { id: 3, title: "Age of Wonders" },
  ];
  assert.deepEqual(sortedIds(list, {}, "alphabetical"), [3, 2, 1]);
});

test("sales sorting uses the biggest linked-store discount and ignores unavailable prices", () => {
  const list = [
    { id: 1, offers: [{ store: "steam" }, { store: "gog" }] },
    { id: 2, offers: [{ store: "steam" }] },
    { id: 3, offers: [{ store: "steam" }] },
    { id: 4, offers: [{ store: "gog" }] },
  ];
  const currentPrices = {
    "1:steam": { status: "priced", discount: 10 },
    "1:gog": { status: "priced", discount: 80 },
    "2:steam": { status: "priced", discount: 50 },
    "3:steam": { status: "error", discount: 100 },
  };
  assert.deepEqual(sortedIds(list, currentPrices, "sales"), [1, 2, 4, 3]);
  assert.deepEqual(sortedIds(list, {}, "sales"), [4, 3, 2, 1]);
});

test("changing the sort control reorders rendered cards and keeps the selection on rerender", () => {
  vm.runInContext(`
    games = [
      { id: 1, title: "Alpha", image: "", offers: [{ store: "steam", url: "" }] },
      { id: 2, title: "Zulu", image: "", offers: [{ store: "gog", url: "" }] },
    ];
    prices = { "1:steam": { status: "priced", currency: "USD", final: 100, discount: 80 } };
  `, context);
  const sort = elements.get("#sort");
  const cards = elements.get("#games");
  for (const [mode, first, second] of [
    ["date", "Zulu", "Alpha"], ["alphabetical", "Alpha", "Zulu"], ["sales", "Alpha", "Zulu"],
  ]) {
    sort.value = mode;
    sort.listeners.change();
    assert.ok(cards.innerHTML.indexOf(`<h3>${first}</h3>`) < cards.innerHTML.indexOf(`<h3>${second}</h3>`));
  }
  vm.runInContext("render()", context);
  assert.equal(sort.value, "sales");
});

test("filtering never replaces a populated collection with the welcome screen", () => {
  const filter = elements.get("#filter");
  vm.runInContext('games = []; render()', context);
  assert.equal(elements.get("#welcome").hidden, false);
  assert.equal(elements.get("#collection").hidden, true);
  vm.runInContext('games = ["Heavy Rain", "Wizardry"].map((title, id) => ({ title, id, offers: [] })); render()', context);
  filter.value = " HEAVY  ra ";
  filter.listeners.input();
  assert.match(elements.get("#games").innerHTML, /Heavy Rain/);
  assert.doesNotMatch(elements.get("#games").innerHTML, /Wizardry/);
  filter.value = "not saved";
  filter.listeners.input();
  assert.equal(elements.get("#no-matches").hidden, false);
  assert.equal(elements.get("#welcome").hidden, true);
  assert.equal(elements.get("#collection").hidden, false);
  assert.equal(elements.get("#count").textContent, "0 of 2 games");
  filter.focus = () => {};
  elements.get("#clear-filter").listeners.click();
  assert.match(elements.get("#games").innerHTML, /Wizardry/);
  assert.equal(elements.get("#no-matches").hidden, true);
});

test("sale count counts games, and the sale toggle combines with the title filter", () => {
  vm.runInContext(`games = ["Heavy Rain","Rain World"].map((title,id) => ({title,id,offers:[{store:"steam"},{store:"gog"}]}));
    prices = {"0:steam":{status:"priced",discount:50}, "0:gog":{status:"priced",discount:20}}; render()`, context);
  assert.equal(elements.get("#count").textContent, "2 games · 1 on sale");
  const toggle = elements.get("#sale-only");
  toggle.checked = true;
  toggle.listeners.change();
  assert.equal(elements.get("#count").textContent, "1 of 2 games");
  assert.doesNotMatch(elements.get("#games").innerHTML, /Rain World/);
  elements.get("#filter").value = "world";
  elements.get("#filter").listeners.input();
  assert.equal(elements.get("#no-matches").hidden, false);
  elements.get("#clear-filter").listeners.click();
  assert.equal(toggle.checked, false);
  assert.match(elements.get("#games").innerHTML, /Rain World/);
});

test("sort selection survives page reload and tolerates unavailable or invalid storage", async () => {
  const saved = new Map();
  const storage = {
    getItem: (key) => saved.get(key) ?? null,
    setItem: (key, value) => saved.set(key, value),
  };
  async function page(localStorage) {
    const ui = new Map();
    const fresh = vm.createContext({
      localStorage,
      setTimeout: () => 1,
      clearTimeout: () => {},
      document: {
        querySelector(selector) {
          if (!ui.has(selector)) ui.set(selector, {
            value: selector === "#sort" ? "sales" : "",
            listeners: {}, addEventListener(event, listener) { this.listeners[event] = listener; },
          });
          return ui.get(selector);
        },
      },
      fetch: async () => ({ ok: true, json: async () => ({
        country: "US",
        games: [
          { id: 1, title: "Alpha", image: "", offers: [{ store: "steam", url: "" }] },
          { id: 2, title: "Zulu", image: "", offers: [{ store: "gog", url: "" }] },
        ],
        prices: { "1:steam": { status: "priced", currency: "USD", initial: 100, final: 50, discount: 50 } },
      }) }),
    });
    vm.runInContext(fs.readFileSync("static/app.js", "utf8"), fresh);
    await new Promise((resolve) => setImmediate(resolve));
    return ui;
  }
  let ui = await page(storage);
  for (const [mode, first] of [["alphabetical", "Alpha"], ["sales", "Alpha"], ["date", "Zulu"]]) {
    ui.get("#sort").value = mode;
    ui.get("#sort").listeners.change();
    ui = await page(storage);
    assert.equal(ui.get("#sort").value, mode);
    assert.ok(ui.get("#games").innerHTML.indexOf(`<h3>${first}</h3>`) <
              ui.get("#games").innerHTML.indexOf(`<h3>${first === "Alpha" ? "Zulu" : "Alpha"}</h3>`));
  }
  saved.set("wishlist-sort", "invalid");
  assert.equal((await page(storage)).get("#sort").value, "sales");
  const blocked = await page({
    getItem() { throw new Error("blocked"); },
    setItem() { throw new Error("blocked"); },
  });
  blocked.get("#sort").value = "alphabetical";
  assert.doesNotThrow(() => blocked.get("#sort").listeners.change());
  assert.ok(blocked.get("#games").innerHTML.indexOf("<h3>Alpha</h3>") <
            blocked.get("#games").innerHTML.indexOf("<h3>Zulu</h3>"));
});

test("card sale label shows the largest linked-store discount only while a sale is known", () => {
  vm.runInContext(`
    games = [{ id: 1, title: "Game", image: "", offers: [
      { store: "steam", url: "" }, { store: "gog", url: "" },
    ] }];
    prices = {
      "1:steam": { status: "priced", currency: "USD", final: 100, discount: 25 },
      "1:gog": { status: "priced", currency: "USD", initial: 200, final: 80, discount: 60 },
    };
    render();
  `, context);
  const cards = elements.get("#games");
  assert.match(cards.innerHTML, /class="sale-label">60% off!</);
  assert.match(cards.innerHTML, /class="offer best">.*?class="original">\$2\.00<\/span><span class="discount">−60%/);
  for (const price of [
    { status: "priced", currency: "USD", final: 100, discount: 0 },
    { status: "error", discount: 90 },
    { status: "unavailable" },
    { status: "free" },
    undefined,
  ]) {
    context.cardPrice = price;
    vm.runInContext('prices = { "1:steam": cardPrice }; render();', context);
    assert.doesNotMatch(cards.innerHTML, /sale-label|% off!/);
  }
});

test("import submits the selected store and reports the result", async () => {
  const calls = [];
  context.fetch = async (path, options = {}) => {
    calls.push({ path, options });
    const data = path === "/api/import"
      ? { added: 2, linked: 1, store_linked: 4, match_failed: 1, skipped: 3, failed: 1, ambiguous_empty: false }
      : path === "/api/wishlist" ? { games: [], country: "US" } : { prices: {}, country: "US" };
    return { ok: true, json: async () => data };
  };
  elements.get("#import-store").value = "gog";
  elements.get("#import-store").listeners.change();
  assert.equal(elements.get("#import-steam").hidden, true);
  assert.equal(elements.get("#import-gog").hidden, false);
  context.document.querySelector("#gog-source").value = '{"wishlist":{"123":true},"checksum":"example"}';
  await elements.get("#import-form").listeners.submit({ preventDefault() {} });
  const request = calls.find((call) => call.path === "/api/import");
  assert.equal(JSON.parse(request.options.body).store, "gog");
  assert.equal(JSON.parse(request.options.body).source, '{"wishlist":{"123":true},"checksum":"example"}');
  assert.equal(elements.get("#gog-source").value, "");
  assert.match(elements.get("#import-status").textContent, /Added 2, linked 1 existing games, found 4 matching store listings, already present 3, unavailable 1/);
  assert.match(elements.get("#import-status").textContent, /1 store searches failed/);
  assert.equal(elements.get("#import-submit").disabled, false);
  assert.equal(calls.some((call) => call.path.startsWith("/api/prices")), false);
});

test("prices load only on explicit refresh, not startup, add, link, or region change", async () => {
  const calls = [];
  const ui = new Map();
  let country = "US";
  let wishlist = [];
  let releasePrice;
  const fresh = vm.createContext({
    setTimeout: () => 1,
    clearTimeout: () => {},
    document: {
      querySelector(selector) {
        if (!ui.has(selector)) ui.set(selector, {
          listeners: {},
          addEventListener(event, listener) { this.listeners[event] = listener; },
          close() {}, showModal() {}, focus() {}, requestSubmit() {},
        });
        return ui.get(selector);
      },
    },
    fetch: async (path, options = {}) => {
      calls.push(path);
      let data = {};
      if (path === "/api/wishlist") data = { games: wishlist, country };
      else if (path === "/api/settings") {
        country = JSON.parse(options.body).country.toUpperCase();
        data = { country };
      } else if (path === "/api/games") {
        wishlist = [{ id: 1, title: "Game", image: "", offers: [{ store: "steam", url: "" }] }];
        data = { id: 1 };
      } else if (path === "/api/games/1/offers") {
        wishlist[0].offers.push({ store: "gog", url: "" });
      } else if (path === "/api/prices") {
        if (releasePrice) await new Promise((resolve) => { releasePrice = resolve; });
        data = { country, prices: { "1:steam": { status: "priced", currency: "USD", initial: 100, final: 100 } } };
      }
      return { ok: true, json: async () => data };
    },
  });
  vm.runInContext(fs.readFileSync("static/app.js", "utf8"), fresh);
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(calls, ["/api/wishlist"]);
  vm.runInContext('results = [{ store: "steam", title: "Game" }]', fresh);
  const button = { dataset: { result: "0" } };
  await ui.get("#results").listeners.click({ target: { closest: () => button } });
  assert.match(ui.get("#games").innerHTML, /Select Refresh prices/);
  vm.runInContext('linkGame = games[0]; results = [{ store: "gog", title: "Game" }]', fresh);
  await ui.get("#results").listeners.click({ target: { closest: () => button } });
  assert.equal(calls.some((path) => path.startsWith("/api/prices")), false);
  await ui.get("#refresh").listeners.click();
  assert.equal(calls.filter((path) => path === "/api/prices").length, 1);
  assert.match(ui.get("#games").innerHTML, /\$1\.00/);
  ui.get("#country").value = "DE";
  await ui.get("#country-form").listeners.submit({ preventDefault() {} });
  assert.equal(calls.filter((path) => path.startsWith("/api/prices")).length, 1);
  assert.doesNotMatch(ui.get("#games").innerHTML, /\$1\.00/);
  assert.match(ui.get("#games").innerHTML, /Select Refresh prices/);
  releasePrice = true;
  const pending = ui.get("#refresh").listeners.click();
  await new Promise((resolve) => setImmediate(resolve));
  ui.get("#country").value = "FR";
  await ui.get("#country-form").listeners.submit({ preventDefault() {} });
  releasePrice();
  await pending;
  assert.doesNotMatch(ui.get("#games").innerHTML, /\$1\.00/);
  assert.equal(ui.get("#refresh").disabled, false);
});

test("refresh this game checks its linked stores and preserves cached prices on partial failure", async () => {
  vm.runInContext(`
    currentCountry = "US";
    games = [{ id: 8, title: "Game", image: "", offers: [
      { store: "steam", product_id: "10", url: "" }, { store: "gog", product_id: "20", url: "" }
    ] }];
    prices = {
      "8:steam": { status: "priced", currency: "USD", initial: 3000, final: 3000 },
      "8:gog": { status: "priced", currency: "USD", initial: 2000, final: 2000 }
    };
    render();
  `, context);
  const cards = elements.get("#games");
  assert.match(cards.innerHTML, /class="offer best"><a[^>]*><span class="price">\$20\.00<\/span> on GOG/);
  const paths = [];
  let release;
  context.fetch = async (path) => {
    paths.push(path);
    if (path.endsWith("/gog")) throw new Error("offline");
    await new Promise((resolve) => { release = resolve; });
    return { ok: true, json: async () => ({
      country: "US", key: "8:steam",
      price: { status: "priced", currency: "USD", initial: 1000, final: 500, discount: 50 },
    }) };
  };
  const button = { dataset: { refreshGame: "8" } };
  const click = () => cards.listeners.click({ target: { closest: (selector) =>
    selector === "[data-refresh-game]" ? button : null } });
  const pending = click();
  assert.match(cards.innerHTML, /Checking price…/);
  await click();
  assert.deepEqual(paths, ["/api/prices/8/steam", "/api/prices/8/gog"]);
  release();
  await pending;
  assert.match(cards.innerHTML, /\$5\.00/);
  assert.match(cards.innerHTML, /\$20\.00/);
  assert.match(cards.innerHTML, /class="offer best"><a[^>]*><span class="price">\$5\.00<\/span> on Steam/);
  assert.match(cards.innerHTML, /50% off!/);
  context.fetch = async () => { throw new Error("offline"); };
  await click();
  assert.match(cards.innerHTML, /\$5\.00/);
  assert.match(cards.innerHTML, /Refresh failed/);
  assert.match(cards.innerHTML, /\$20\.00/);
});

test("a full refresh supersedes a pending single refresh", async () => {
  vm.runInContext(`
    currentCountry = "US";
    games = [{ id: 9, title: "Game", image: "", offers: [{ store: "steam", product_id: "10", url: "" }] }];
    prices = {};
    render();
  `, context);
  let release;
  context.fetch = async (path) => {
    if (path === "/api/prices/9/steam") {
      await new Promise((resolve) => { release = resolve; });
      return { ok: true, json: async () => ({ country: "US", price: { status: "free" } }) };
    }
    return { ok: true, json: async () => ({ country: "US", prices: {
      "9:steam": { status: "priced", currency: "USD", initial: 100, final: 100 },
    } }) };
  };
  const button = { dataset: { refreshGame: "9" } };
  const pending = elements.get("#games").listeners.click({ target: { closest: (selector) =>
    selector === "[data-refresh-game]" ? button : null } });
  await elements.get("#refresh").listeners.click();
  release();
  await pending;
  assert.match(elements.get("#games").innerHTML, /\$1\.00/);
  assert.doesNotMatch(elements.get("#games").innerHTML, />Free</);
});

test("a region change discards an in-flight single price", async () => {
  vm.runInContext(`
    currentCountry = "US";
    games = [{ id: 9, title: "Game", image: "", offers: [{ store: "steam", product_id: "10", url: "" }] }];
    prices = {};
    render();
  `, context);
  let release;
  context.fetch = async (path) => {
    if (path === "/api/prices/9/steam") {
      await new Promise((resolve) => { release = resolve; });
      return { ok: true, json: async () => ({ country: "US", price: { status: "free" } }) };
    }
    return { ok: true, json: async () => path === "/api/settings" ? { country: "DE" } : {
      country: "DE", games: [{ id: 9, title: "Game", image: "", offers: [
        { store: "steam", product_id: "10", url: "" },
      ] }],
    } };
  };
  const button = { dataset: { refreshGame: "9" } };
  const pending = elements.get("#games").listeners.click({ target: { closest: (selector) =>
    selector === "[data-refresh-game]" ? button : null } });
  elements.get("#country").value = "DE";
  await elements.get("#country-form").listeners.submit({ preventDefault() {} });
  release();
  await pending;
  assert.match(elements.get("#games").innerHTML, /Select Refresh prices/);
  assert.doesNotMatch(elements.get("#games").innerHTML, />Free</);
});

test("loads cached prices without refreshing and shows their age and failed refresh", async () => {
  const ui = new Map();
  const calls = [];
  const fresh = vm.createContext({
    setTimeout: () => 1,
    clearTimeout: () => {},
    document: {
      querySelector(selector) {
        if (!ui.has(selector)) ui.set(selector, {
          listeners: {}, addEventListener(event, listener) { this.listeners[event] = listener; },
        });

        return ui.get(selector);
      },
    },
    fetch: async (path) => {
      calls.push(path);
      return { ok: true, json: async () => ({
        country: "US",
        games: [{ id: 1, title: "Game", image: "", offers: [{ store: "steam", product_id: "10", url: "" }] }],
        prices: { "1:steam": { status: "priced", currency: "USD", initial: 1000, final: 500,
                                discount: 50, checked_at: "2026-01-01T12:00:00+00:00", refresh_error: true } },
      }) };
    },
  });
  vm.runInContext(fs.readFileSync("static/app.js", "utf8"), fresh);
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(calls, ["/api/wishlist"]);
  assert.match(ui.get("#games").innerHTML, /\$5\.00/);
  assert.match(ui.get("#games").innerHTML, /title="Last checked: [^"]+"/);
  assert.match(ui.get("#games").innerHTML, /Refresh failed/);
  assert.doesNotMatch(ui.get("#games").innerHTML, />Checked /);
  assert.match(ui.get("#games").innerHTML, /Stale \(\d+h\)/);
  assert.match(ui.get("#games").innerHTML, /50% off!/);
});

test("marks a price stale while the page remains open without fetching prices", async () => {
  let now = Date.parse("2026-12-22T12:00:00Z");
  const checkedAt = new Date(now - 86400000 + 10).toISOString();
  const label = { dataset: { checkedAt }, textContent: "" };
  let timer;
  let delay;
  const calls = [];
  const ui = new Map();
  class Clock extends Date { static now() { return now; } }
  const fresh = vm.createContext({
    Date: Clock,
    setTimeout(callback, ms) { timer = callback; delay = ms; return 1; },
    clearTimeout() {},
    document: {
      querySelectorAll() { return [label]; },
      querySelector(selector) {
        if (!ui.has(selector)) ui.set(selector, {
          listeners: {}, addEventListener(event, listener) { this.listeners[event] = listener; },
        });
        return ui.get(selector);
      },
    },
    fetch: async (path) => {
      calls.push(path);
      return { ok: true, json: async () => ({
        country: "US",
        games: [{ id: 1, title: "Game", image: "", offers: [{ store: "steam", product_id: "10", url: "" }] }],
        prices: { "1:steam": { status: "free", checked_at: checkedAt } },
      }) };
    },
  });
  vm.runInContext(fs.readFileSync("static/app.js", "utf8"), fresh);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(delay, 11);
  assert.doesNotMatch(ui.get("#games").innerHTML, /Stale/);
  now += delay;
  timer();
  assert.match(ui.get("#games").innerHTML, /Stale \(24h\)/);
  assert.equal(delay, 3600000 - 1);
  now += delay;
  timer();
  assert.equal(label.textContent, "Stale (25h)");
  assert.deepEqual(calls, ["/api/wishlist"]);
});
