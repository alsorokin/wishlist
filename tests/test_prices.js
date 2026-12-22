const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");

const elements = new Map();
const context = vm.createContext({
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
  return vm.runInContext("priceMarkup(testPrice)", context);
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

function sortedIds(list, currentPrices, mode) {
  context.sortList = list;
  context.sortPrices = currentPrices;
  context.sortMode = mode;
  return Array.from(vm.runInContext("sortedGames(sortList, sortPrices, sortMode).map(game => game.id)", context));
}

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

test("card sale label shows the largest linked-store discount only while a sale is known", () => {
  vm.runInContext(`
    games = [{ id: 1, title: "Game", image: "", offers: [
      { store: "steam", url: "" }, { store: "gog", url: "" },
    ] }];
    prices = {
      "1:steam": { status: "priced", currency: "USD", final: 100, discount: 25 },
      "1:gog": { status: "priced", currency: "USD", final: 100, discount: 60 },
    };
    render();
  `, context);
  const cards = elements.get("#games");
  assert.match(cards.innerHTML, /class="sale-label">60% off!</);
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
});
