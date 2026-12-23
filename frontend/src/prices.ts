import type { Game, Prices } from './api'

export const hour = 3_600_000
export const syncAge = 6 * hour
const staleAge = 24 * hour
export type Sort = 'date' | 'alphabetical' | 'sales'

export function money(amount: number, currency: string) {
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(amount / 100)
  } catch {
    return `${currency} ${(amount / 100).toFixed(2)}`
  }
}

export function staleLabel(checked: number, now: number) {
  return now - checked > staleAge ? `Stale (${Math.floor((now - checked) / hour)}h)` : ''
}

export function nextAgeUpdate(checked: number, now: number) {
  if (!Number.isFinite(checked)) return Infinity
  return now - checked <= staleAge ? checked + staleAge + 1 :
    checked + (Math.floor((now - checked) / hour) + 1) * hour
}

export function nextSync(games: Game[], prices: Prices) {
  let next = Infinity
  for (const game of games) {
    for (const { store } of game.offers) {
      const price = prices[`${game.id}:${store}`]
      if (price?.refresh_error) continue
      const checked = Date.parse(price?.checked_at ?? '')
      if (!Number.isFinite(checked)) return 0
      next = Math.min(next, checked + syncAge)
    }
  }
  return next
}

export function largestDiscount(game: Game, prices: Prices) {
  return Math.max(0, ...game.offers.map(({ store }) => {
    const price = prices[`${game.id}:${store}`]
    return price?.status === 'priced' ? price.discount || 0 : 0
  }))
}

export function rankedOffers(game: Game, prices: Prices) {
  const currencies = new Set<string>()
  const entries = game.offers.map(offer => {
    const key = `${game.id}:${offer.store}`
    const price = prices[key]
    const priced = price?.status === 'priced' && Number.isFinite(price.final) && price.final >= 0 &&
      typeof price.currency === 'string' && price.currency.length > 0
    if (priced) currencies.add(price.currency.toUpperCase())
    return { key, offer, price, rank: price?.status === 'free' ? 0 : priced ? 1 : 2,
      amount: priced ? price.final : 0 }
  })
  const comparable = currencies.size === 1
  return entries.sort((a, b) => a.rank - b.rank || (comparable ? a.amount - b.amount : 0))
    .map((entry, index) => ({
      ...entry,
      lowest: index === 0 && (entry.rank === 0 || (entry.rank === 1 && comparable)),
    }))
}

export function sortedGames(list: Game[], prices: Prices, mode: Sort) {
  const newestFirst = (a: Game, b: Game) =>
    (b.created_at || '').localeCompare(a.created_at || '') || b.id - a.id
  return [...list].sort((a, b) => {
    if (mode === 'alphabetical') {
      return a.title.localeCompare(b.title, 'en', { sensitivity: 'base', numeric: true }) || newestFirst(a, b)
    }
    if (mode === 'sales') return largestDiscount(b, prices) - largestDiscount(a, prices) || newestFirst(a, b)
    return newestFirst(a, b)
  })
}
