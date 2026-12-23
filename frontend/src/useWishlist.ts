import { onScopeDispose, reactive, ref, shallowReactive, watchEffect } from 'vue'
import { api, errorMessage, type Game, type Offer, type Prices, type Settings, type Store } from './api'
import { nextAgeUpdate, nextSync } from './prices'

const regionWarning = 'Region changed in another session. Reload the page before checking prices.'

export function useWishlist() {
  const games = ref<Game[]>([])
  const prices = ref<Prices>({})
  const settings = ref<Settings>({ country: '', auto_sync: false })
  const loaded = ref(false)
  const message = reactive({ text: '', error: false })
  const now = ref(Date.now())
  const refreshing = ref(false)
  const pending = shallowReactive(new Map<string, symbol>())
  let revision = 0
  let loadId = 0

  function notice(text: string, error = false) {
    Object.assign(message, { text, error })
  }

  function cancelRefresh() {
    ++revision
    refreshing.value = false
    pending.clear()
  }

  onScopeDispose(() => {
    ++loadId
    cancelRefresh()
  })

  async function load() {
    const id = ++loadId
    const data = await api.wishlist()
    if (id !== loadId) return
    if (settings.value.country !== data.country) cancelRefresh()
    games.value = data.games
    prices.value = data.prices ?? {}
    settings.value = { country: data.country, auto_sync: data.auto_sync === true }
    loaded.value = true
    now.value = Date.now()
    if (settings.value.auto_sync && nextSync(games.value, prices.value) <= now.value) {
      await refresh(true)
    }
  }

  async function refresh(automatic = false) {
    if (refreshing.value) return
    const version = ++revision
    refreshing.value = true
    pending.clear()
    try {
      const data = await api.prices(automatic)
      if (version !== revision) return
      if (data.country !== settings.value.country) return notice(regionWarning, true)
      prices.value = data.prices
      const failed = Object.values(data.prices).some(p => p?.status === 'error' || p?.refresh_error)
      if (!automatic) notice(failed
        ? 'Some prices could not be refreshed; cached prices are shown where available.'
        : `Prices checked for ${data.country} just now.`, failed)
    } catch (error) {
      if (version === revision && !automatic) notice(errorMessage(error), true)
    } finally {
      if (version === revision) {
        refreshing.value = false
        now.value = Date.now()
      }
    }
  }

  async function refreshOffer(id: number, { store, product_id }: Offer) {
    const key = `${id}:${store}`
    if (refreshing.value || pending.has(key)) return
    const token = Symbol()
    pending.set(key, token)
    const isCurrent = () => pending.get(key) === token && games.value.some(game =>
      game.id === id && game.offers.some(offer => offer.store === store && offer.product_id === product_id))
    function failed() {
      const cached = prices.value[key]
      prices.value[key] = cached && cached.status !== 'error'
        ? { ...cached, refresh_error: true } : { status: 'error' }
    }
    try {
      const data = await api.price(id, store)
      if (!isCurrent()) return
      if (data.country === settings.value.country) prices.value[key] = data.price
      else {
        failed()
        notice(regionWarning, true)
      }
    } catch {
      if (isCurrent()) failed()
    } finally {
      if (pending.get(key) === token) {
        pending.delete(key)
        now.value = Date.now()
      }
    }
  }

  function refreshGame(game: Game) {
    return Promise.all(game.offers.map(offer => refreshOffer(game.id, offer)))
  }

  watchEffect(onCleanup => {
    const current = now.value
    const due = settings.value.auto_sync && !refreshing.value
      ? nextSync(games.value, prices.value) : Infinity
    // Overdue prices were attempted on load. Don't loop if the server couldn't update them.
    let wake = due > current ? due : Infinity
    for (const price of Object.values(prices.value)) {
      if (price?.checked_at && price.status !== 'error') {
        wake = Math.min(wake, nextAgeUpdate(Date.parse(price.checked_at), current))
      }
    }
    if (!Number.isFinite(wake)) return
    const timer = setTimeout(() => {
      now.value = Date.now()
      if (due > current && now.value >= due) void refresh(true)
    }, Math.min(wake - Date.now(), 2_147_483_647))
    onCleanup(() => clearTimeout(timer))
  })

  async function saveSettings(draft: Settings) {
    const saved = await api.settings(draft)
    if (saved.country !== settings.value.country) {
      cancelRefresh()
      prices.value = {}
      notice('Region changed. Select Refresh prices to check prices.')
    }
    await load()
  }

  async function remove(game: Game, store?: Store) {
    if (!store && !confirm(`Remove “${game.title}” from your wishlist?`)) return
    try {
      await api.remove(game.id, store)
      if (refreshing.value) {
        cancelRefresh()
        notice('Wishlist changed. Select Refresh prices to check prices.')
      }
      for (const offer of game.offers) {
        if (store && store !== offer.store) continue
        const key = `${game.id}:${offer.store}`
        delete prices.value[key]
        pending.delete(key)
      }
      await load()
    } catch (error) {
      notice(errorMessage(error), true)
    }
  }

  return { games, prices, settings, loaded, message, now, refreshing, pending,
    notice, load, refresh, refreshGame, saveSettings, remove }
}
