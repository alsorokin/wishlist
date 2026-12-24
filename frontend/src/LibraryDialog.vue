<script setup lang="ts">
import { computed, ref, shallowRef, useTemplateRef, watch } from 'vue'
import { api, errorMessage, storeName, type Game, type LibraryMatch,
  type LibraryRecord, type LibrarySnapshot, type Store } from './api'

const props = defineProps<{ wishlist: Game[]; reload: () => Promise<void> }>()
const dialog = useTemplateRef('dialog')
const data = shallowRef<LibrarySnapshot>({ games: [], matches: [] })
const tab = ref<'games' | 'review' | 'import'>('games')
const store = ref<Store>('steam')
const source = ref<'manual' | 'export'>('manual')
const includeDlc = ref(false)
const titles = ref('')
const status = ref('')
const error = ref('')
const busy = ref(false)
const filter = ref('')
const storeFilter = ref<Store | ''>('')
const limit = ref(30)
const expanded = ref<number>()
const action = ref<'match' | 'merge'>('match')
const search = ref('')
const selection = ref<number>()
const matchLabel = {
  pending: 'Possible match', dismissed: 'Dismissed', confirmed: 'Matched', direct: 'Same product',
  confirmed_direct: 'Confirmed and same product (undo keeps product match)',
  overridden: 'Paused by product match', conflict: 'Conflicting listings — separate games',
}

function evidence(claim: LibraryRecord['claims'][number]) {
  if (claim.source === 'manual') return 'Self-reported'
  return claim.product_id ? `Export #${claim.product_id}` : 'Legendary export'
}

const wishlistLabels = computed(() => new Map(props.wishlist.map(game => [
  game.id, `${game.title} · ${game.offers.map(o => `${storeName[o.store]} #${o.product_id}`).join(', ')}`,
])))
const rows = computed(() => {
  const grouped = new Map<number, LibraryMatch[]>()
  for (const match of data.value.matches) {
    if (!grouped.has(match.record_id)) grouped.set(match.record_id, [])
    grouped.get(match.record_id)!.push(match)
  }
  return data.value.games.map(game => {
    const matches = grouped.get(game.id) ?? []
    const review = matches.some(m => m.status === 'pending' || m.status === 'conflict')
    const linked = matches.some(m => ['direct', 'conflict', 'confirmed', 'confirmed_direct'].includes(m.status))
    return { game, matches, review, linked }
  })
})
const reviewCount = computed(() => rows.value.filter(row => row.review).length)
const normalize = (s: string) => s.normalize('NFKC').toLowerCase().trim().replace(/\s+/g, ' ')
const filtered = computed(() => {
  const q = normalize(filter.value)
  return rows.value.filter(({ game, review }) => (tab.value !== 'review' || review)
    && game.claims.some(c => !storeFilter.value || c.store === storeFilter.value)
    && (!q || game.claims.some(c => normalize(c.title).includes(q))))
})
const choices = computed(() => {
  const q = normalize(search.value)
  const options = action.value === 'match' ? [...wishlistLabels.value] :
    data.value.games.filter(g => g.id !== expanded.value).map(g =>
      [g.id, `${g.title} · ${g.claims.map(c => `${storeName[c.store]} (${evidence(c)})`).join(', ')}`] as const)
  return options.filter(([, label]) => normalize(label).includes(q))
})

watch([tab, filter, storeFilter], () => { limit.value = 30; expanded.value = undefined })
watch([expanded, action], () => { search.value = '' })
watch([expanded, action, search], () => { selection.value = undefined })
watch(store, () => { if (source.value === 'export') titles.value = '' })
watch(source, () => { titles.value = '' })

function show(view: typeof tab.value) {
  tab.value = view
  filter.value = storeFilter.value = ''
  status.value = error.value = ''
  expanded.value = undefined
  dialog.value?.scrollTo(0, 0)
}

async function run(change?: () => Promise<unknown>) {
  if (busy.value) return
  busy.value = true
  error.value = status.value = ''
  try {
    if (change) await change()
    data.value = await api.library()
    if (!change && !data.value.games.length) show('import')
    if (change) await props.reload()
  } catch (e) {
    error.value = errorMessage(e)
    dialog.value?.scrollTo(0, 0)
  } finally {
    busy.value = false
  }
}

function open() {
  if (busy.value) return dialog.value?.showModal()
  show('games')
  dialog.value?.showModal()
  run()
}

function submit() {
  run(async () => {
    const result = await api.importLibrary(store.value, titles.value, source.value, includeDlc.value)
    if (!result.failed && !result.excluded_dlc) titles.value = ''
    show('games')
    status.value = `Added ${result.added} · Already present: ${result.skipped}`
    if (result.excluded_dlc) status.value += ` · DLC skipped: ${result.excluded_dlc}. Select “Include DLC” on the Import tab to add it.`
    if (result.failed) {
      const ids = result.unresolved_ids?.slice(0, 10).join(', ')
      const detail = ids ? ` (${ids}${result.failed > 10 ? '…' : ''})` : ''
      error.value = `Unresolved GOG products: ${result.failed}${detail}. Retry the import or paste titles instead.`
    }
  })
}

function choose(game: LibraryRecord) {
  const target = selection.value
  if (!target) return
  const merge = action.value === 'merge'
  if (merge && !window.confirm(`Combine both games under “${game.title}”? Both sources will be kept.`)) return
  run(async () => {
    if (merge) await api.mergeLibrary(game.id, target)
    else await api.setLibraryMatch(game.id, target, 'confirmed')
    expanded.value = undefined
  })
}

function remove(claim: LibraryRecord['claims'][number]) {
  if (window.confirm(`Remove “${claim.title}” from your ${storeName[claim.store]} library in Checkpoint?`)) {
    run(() => api.removeLibraryClaim(claim.id))
  }
}

defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" id="library-dialog" aria-labelledby="library-title" @close="titles = ''">
    <div class="dialog-heading">
      <div><div class="eyebrow">OWNED GAMES</div><h2 id="library-title">Your library</h2></div>
      <button class="icon-button" aria-label="Close" @click="dialog?.close()">×</button>
    </div>
    <div class="tabs actions">
      <button :disabled="busy" :aria-pressed="tab === 'games'" @click="show('games')">Games · {{ rows.length }}</button>
      <button :disabled="busy" :aria-pressed="tab === 'review'" @click="show('review')">Review · {{ reviewCount }}</button>
      <button :disabled="busy" :aria-pressed="tab === 'import'" @click="show('import')">Import</button>
    </div>
    <p role="status" class="status">{{ busy ? 'Working…' : status }}</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <form v-if="tab === 'import'" id="library-import-form" @submit.prevent="submit">
      <p>Importing only adds to your library. It never changes your wishlist or removes games.</p>
      <div class="actions">
        <label>Store
          <select id="library-store" v-model="store" :disabled="busy">
            <option v-for="(name, key) in storeName" :key="key" :value="key">{{ name }}</option>
          </select>
        </label>
        <label>Source
          <select v-model="source" :disabled="busy">
            <option value="manual">Paste titles</option>
            <option value="export">{{ store === 'epic' ? 'Legendary CSV' : 'Owned games JSON' }}</option>
          </select>
        </label>
      </div>
      <p v-if="source === 'manual'">These titles are self-reported and may be incomplete. You can match them to your wishlist later.</p>
      <p v-else-if="store === 'epic'">If you use Legendary, run <code>legendary list-games --csv</code> locally.
        Paste the output including the header. DLC is skipped. Review title matches before they appear on your wishlist.</p>
      <template v-else-if="store === 'gog'">
        <p>Sign in on GOG, then <a href="https://embed.gog.com/user/data/games" target="_blank" rel="noopener noreferrer">open your owned games</a>.
          Paste the JSON containing “owned”. Checkpoint looks up games and packs in GOG’s public catalog.</p>
        <label class="dlc"><input v-model="includeDlc" type="checkbox" :disabled="busy"> Include DLC</label>
      </template>
      <p v-else>Paste a Steam GetOwnedGames response with app names (include_appinfo). Visibility and free-game settings can affect coverage.</p>
      <label for="library-titles">{{ source === 'manual' ? 'Owned titles, one per line' : store === 'epic' ? 'Legendary CSV' : 'Owned games JSON' }}
        <textarea id="library-titles" v-model="titles" rows="6" maxlength="524288" :disabled="busy"
          :placeholder="source === 'manual' ? 'Portal 2\nHollow Knight' : 'Paste the response, not the URL'" required></textarea>
      </label>
      <small>Never paste passwords, keys, tokens or cookies. Up to 10,000 games per import.</small>
      <button class="primary" :disabled="busy || !titles.trim()">Import owned games</button>
    </form>
    <template v-else>
      <div class="actions filters">
        <input v-model="filter" type="search" aria-label="Filter library" placeholder="Filter by title…">
        <select v-model="storeFilter" aria-label="Filter by store">
          <option value="">All stores</option>
          <option v-for="(name, key) in storeName" :key="key" :value="key">{{ name }}</option>
        </select>
      </div>
      <p v-if="tab === 'review'">Confirm only the same edition. Matches show ownership without changing price listings.</p>
      <p v-if="!filtered.length && !busy && !error" class="empty">
        {{ filter || storeFilter ? 'No games match these filters.' : tab === 'review' ? 'Nothing to review.' : 'Import games to start your library.' }}
      </p>
      <article v-for="{ game, matches, linked } in filtered.slice(0, limit)" :key="game.id">
        <div class="actions">
          <strong>{{ game.title }}</strong>
          <button class="small-button" :aria-expanded="expanded === game.id" :disabled="busy"
            @click="expanded = expanded === game.id ? undefined : game.id; action = linked || !wishlist.length ? 'merge' : 'match'">
            {{ expanded === game.id ? 'Done' : 'Manage' }}
          </button>
        </div>
        <div v-for="claim in game.claims" :key="claim.id" class="actions claim">
          <small><b>{{ storeName[claim.store] }}</b> · {{ evidence(claim) }}
            {{ claim.title !== game.title ? ` · ${claim.title}` : '' }}</small>
          <template v-if="expanded === game.id">
            <button v-if="game.claims.length > 1" class="small-button" :disabled="busy"
              @click="run(() => api.splitLibraryClaim(claim.id))">Separate</button>
            <button class="small-button danger" :disabled="busy" @click="remove(claim)">Remove</button>
          </template>
        </div>
        <div v-for="m in matches" :key="m.entry_id" class="actions match">
          <small>{{ matchLabel[m.status] }}:
            {{ wishlistLabels.get(m.entry_id) ?? m.title }}</small>
          <template v-if="m.status === 'pending'">
            <button class="small-button confirm" :disabled="busy" @click="run(() => api.setLibraryMatch(game.id, m.entry_id, 'confirmed'))">Confirm</button>
            <button class="small-button" :disabled="busy" @click="run(() => api.setLibraryMatch(game.id, m.entry_id, 'dismissed'))">Dismiss</button>
          </template>
          <button v-else-if="!['direct', 'conflict'].includes(m.status)" class="small-button" :disabled="busy"
            @click="run(() => api.removeLibraryMatch(game.id, m.entry_id))">Undo</button>
        </div>
        <form v-if="expanded === game.id && ((!linked && wishlist.length) || rows.length > 1)" class="manage" @submit.prevent="choose(game)">
          <select v-model="action" aria-label="Action">
            <option v-if="!linked && wishlist.length" value="match">Match to wishlist</option>
            <option v-if="rows.length > 1" value="merge">Combine library games</option>
          </select>
          <input v-model="search" type="search" placeholder="Find a game…" aria-label="Find a game">
          <select v-model="selection" aria-label="Choose a game" required>
            <option :value="undefined" disabled>{{ choices.length ? 'Choose a game' : 'No games found' }}</option>
            <option v-for="[id, label] in choices.slice(0, 100)" :key="id" :value="id">{{ label }}</option>
          </select>
          <small v-if="choices.length > 100">Showing the first 100. Type to narrow the list.</small>
          <button class="primary" :disabled="busy || !selection">{{ action === 'match' ? 'Confirm match' : 'Combine games' }}</button>
        </form>
      </article>
      <button v-if="filtered.length > limit" class="secondary" @click="limit += 30">Show more</button>
    </template>
  </dialog>
</template>

<style scoped>
dialog { width: min(680px, calc(100% - 24px)); padding: clamp(16px, 4vw, 28px); overflow-wrap: anywhere; }
.tabs { margin: 20px 0; border-bottom: 1px solid var(--line); gap: 4px; }
.tabs button { border: 0; background: none; padding: 10px 8px; font-weight: 700; color: var(--muted); border-bottom: 2px solid transparent; }
.tabs button[aria-pressed=true] { border-color: var(--lime); color: var(--lime); }
.tabs button:hover, b, label { color: var(--white); }
p, small { color: #b5b6c0; line-height: 1.55; }
.status:not(:empty), [role=alert], .filters { margin-bottom: 14px; }
.status, a, .confirm { color: var(--lime); }
[role=alert], .danger { color: #ffaaa0; }
form { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
form button { justify-self: start; }
label { display: grid; gap: 7px; flex: 1 1 170px; min-width: 0; }
select, textarea { color: var(--white); background: #20232d; padding: 12px; border: 1px solid #3c3e49; border-radius: 6px; }
input, select, textarea { min-width: 0; width: 100%; }
.dlc { display: flex; align-items: center; }
.dlc input { width: auto; margin: 0; accent-color: var(--lime); }
textarea { line-height: 1.5; resize: vertical; }
.filters input, strong, small { flex: 1 1 160px; min-width: 0; }
.filters select { width: auto; }
article { padding: 15px 0; border-bottom: 1px solid var(--line); }
strong { font: 700 18px "Space Grotesk", sans-serif; }
.claim, .match { align-items: center; margin-top: 6px; }
.match, .manage { padding: 12px; background: var(--bg); border-radius: 6px; margin-top: 10px; }
.empty { padding: 32px 0; text-align: center; }
</style>
