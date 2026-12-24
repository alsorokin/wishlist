<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, useTemplateRef, watch } from 'vue'
import { errorMessage } from './api'
import { largestDiscount, sortedGames, type Sort } from './prices'
import { useWishlist } from './useWishlist'
import SearchDialog from './SearchDialog.vue'
import ImportDialog from './ImportDialog.vue'
import LibraryDialog from './LibraryDialog.vue'
import GameCard from './GameCard.vue'

const { games, prices, settings, loaded, message, now, refreshing, pending,
  notice, load, refresh, refreshGame, saveSettings, remove } = useWishlist()
const search = useTemplateRef('search')
const importer = useTemplateRef('importer')
const library = useTemplateRef('library')
const region = useTemplateRef('region')
const filter = useTemplateRef('filter')
const draft = ref({ ...settings.value })
const query = ref('')
const saleOnly = ref(false)

function preference<T extends string>(key: string, values: T[]) {
  const selection = ref<T>(values[0])
  try {
    const saved = localStorage.getItem(key)
    selection.value = values.find(value => value === saved) ?? values[0]
  } catch { /* Storage is optional. */ }
  watch(selection, value => {
    try { localStorage.setItem(key, value) } catch { /* Keep the in-memory preference. */ }
  })
  return selection
}

const sort = preference<Sort>('wishlist-sort', ['sales', 'date', 'alphabetical'])
const layout = preference('wishlist-layout', ['grid', 'list'])
const normalize = (title: string) => title.normalize('NFKC').toLowerCase().trim().replace(/\s+/g, ' ')
const normalizedQuery = computed(() => normalize(query.value))
const discounted = computed(() => new Set(games.value.filter(game => largestDiscount(game, prices.value) > 0)))
const visible = computed(() => {
  const filtered = games.value.filter(game =>
    (!normalizedQuery.value || normalize(game.title).includes(normalizedQuery.value)) &&
    (!saleOnly.value || discounted.value.has(game)))
  return sortedGames(filtered, prices.value, sort.value)
})
const count = computed(() => {
  const total = `${games.value.length} ${games.value.length === 1 ? 'game' : 'games'}`
  return normalizedQuery.value || saleOnly.value
    ? `${visible.value.length} of ${total}` : `${total} · ${discounted.value.size} on sale`
})
const regionName = computed(() => {
  const country = settings.value.country
  try { return new Intl.DisplayNames(['en'], { type: 'region' }).of(country) ?? country }
  catch { return country }
})

function clearFilter() {
  query.value = ''
  saleOnly.value = false
  filter.value?.focus()
}

watch(settings, value => { draft.value = { ...value } })
watch(games, list => {
  if (!list.length) clearFilter()
})

async function save() {
  try {
    await saveSettings({ ...draft.value })
    if (region.value) region.value.open = false
  } catch (error) { notice(errorMessage(error), true) }
}

function closeOutsideMenu(event: MouseEvent) {
  const menu = document.querySelector<HTMLDetailsElement>('.card-menu[open]')
  if (menu && !menu.contains(event.target as Node)) menu.open = false
}

onMounted(() => {
  document.addEventListener('click', closeOutsideMenu)
  load().catch(error => notice(errorMessage(error), true))
})
onUnmounted(() => document.removeEventListener('click', closeOutsideMenu))
</script>

<template>
  <section class="intro" id="welcome" :hidden="!loaded || games.length > 0">
    <div>
      <div class="eyebrow"><span class="live-dot"></span> YOUR NEXT ADVENTURE AWAITS</div>
      <h1>All your games.<br><em>One little list.</em></h1>
      <p>Keep track of the games you want, and see what they cost across your favorite stores.</p>
      <div class="actions">
        <button class="primary" id="open-search" @click="search?.open()">＋ &nbsp; Add a game</button>
        <button class="secondary" id="open-import" @click="importer?.open()">↓ &nbsp; Import wishlist</button>
        <button class="secondary" id="open-library" @click="library?.open()">Library</button>
      </div>
    </div>
    <div class="intro-art" aria-hidden="true"><span>✦</span><strong>WISHLIST<br>MODE<br>ON<span>.</span></strong><small>GOOD GAMES AHEAD ↗</small></div>
  </section>

  <div id="notice" role="status" aria-live="polite" :class="{ error: message.error }">{{ message.text }}</div>
  <section class="wishlist" id="collection" :hidden="!games.length">
    <div class="section-heading">
      <div><h1>Your wishlist</h1><p class="collection-summary"><span aria-hidden="true">✦</span> <span id="count" aria-live="polite">{{ count }}</span></p></div>
      <div class="actions">
        <button class="primary" id="collection-search" @click="search?.open()">＋ &nbsp; Add a game</button>
        <button class="secondary" id="collection-import" @click="importer?.open()">Import wishlist</button>
        <button class="secondary" id="collection-library" @click="library?.open()">Library</button>
      </div>
    </div>
    <div class="toolbar">
      <label class="filter-field">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg>
        <input id="filter" ref="filter" v-model="query" type="search" placeholder="Filter your wishlist…" aria-label="Filter your wishlist by title">
      </label>
      <label class="sale-filter"><input type="checkbox" id="sale-only" v-model="saleOnly"> On sale</label>
      <div class="sort-controls">
        <label for="sort">Sort by</label>
        <select id="sort" v-model="sort">
          <option value="sales">Biggest discount</option>
          <option value="date">Date added</option>
          <option value="alphabetical">Alphabetical</option>
        </select>
      </div>
      <fieldset class="view-switch">
        <legend>Wishlist layout</legend>
        <label><input id="view-grid" v-model="layout" type="radio" name="layout" value="grid"><span>Grid</span></label>
        <label><input id="view-list" v-model="layout" type="radio" name="layout" value="list"><span>List</span></label>
      </fieldset>
      <div class="controls">
        <details id="region" ref="region">
          <summary>Prices for <span id="region-name">{{ regionName }}</span></summary>
          <form id="country-form" @submit.prevent="save">
            <label for="country">Two-letter country code</label>
            <input id="country" v-model="draft.country" name="country" maxlength="2" minlength="2" pattern="[A-Za-z]{2}" aria-label="Two-letter country code" required>
            <label class="auto-sync-setting"><input id="auto-sync" v-model="draft.auto_sync" type="checkbox"> Automatic price sync (every 6 hours)</label>
            <button type="submit" class="small-button">Save</button>
            <p class="store-note">Store availability and currency may vary by region.</p>
          </form>
        </details>
        <button id="refresh" class="secondary" :disabled="refreshing" @click="refresh()">
          <svg class="refresh-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8.1 8.1 0 0 0-15.5-2M4 4v5h5M4 13a8.1 8.1 0 0 0 15.5 2M20 20v-5h-5"/></svg>Refresh prices
        </button>
      </div>
    </div>
    <div id="games" class="games">
      <GameCard v-for="game in visible" :key="game.id" :game="game" :prices="prices" :now="now"
        :refreshing="refreshing" :pending="pending" @refresh="refreshGame(game)"
        @link="search?.open(game)" @remove="remove(game, $event)" />
    </div>
    <p id="no-matches" role="status" :hidden="!games.length || visible.length > 0">
      No games match this filter. <button class="small-button" id="clear-filter" @click="clearFilter">Clear filter</button>
    </p>
  </section>
  <SearchDialog ref="search" :reload="load" @warning="notice($event, true)" />
  <ImportDialog ref="importer" :reload="load" @notice="notice" />
  <LibraryDialog ref="library" :reload="load" :wishlist="games" />
</template>
