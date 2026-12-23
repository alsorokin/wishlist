import { afterEach, describe, expect, test, vi } from 'vitest'
import { effectScope, nextTick } from 'vue'
import { api, type Prices } from '../src/api'
import { hour, largestDiscount, money, nextSync, rankedOffers, sortedGames, staleLabel } from '../src/prices'
import { useWishlist } from '../src/useWishlist'
import { game, priced } from './fixtures'

test.each([
  [1339, 'USD', '$13.39'], [299, 'EUR', '€2.99'], [30200, 'JPY', '¥302'],
  [299, 'CAD', 'CA$2.99'], [100, 'invalid', 'invalid 1.00'],
] as const)('formats %i hundredths in %s', (amount, currency, expected) => {
  expect(money(amount, currency)).toBe(expected)
})

test('ranks free, comparable and unknown offers without mutating ties or comparing different currencies', () => {
  const item = game(1, 'Game', ['steam', 'gog', 'epic'])
  const prices: Prices = { '1:steam': priced(1200), '1:gog': priced(299), '1:epic': { status: 'free' } }
  const order = () => rankedOffers(item, prices).map(entry => entry.offer.store)
  expect(order()).toEqual(['epic', 'gog', 'steam'])
  prices['1:steam'] = priced(299)
  expect(order()).toEqual(['epic', 'steam', 'gog'])
  prices['1:steam'] = priced(999, 0, 'EUR')
  prices['1:epic'] = priced(100)
  expect(order()).toEqual(['steam', 'gog', 'epic'])
  expect(rankedOffers(item, prices).some(entry => entry.lowest)).toBe(false)
  prices['1:steam'] = { status: 'error' }
  expect(order()).toEqual(['epic', 'gog', 'steam'])
  delete prices['1:gog']
  expect(order()).toEqual(['epic', 'steam', 'gog'])
  expect(item.offers.map(offer => offer.store)).toEqual(['steam', 'gog', 'epic'])
})

test('orders sales by largest linked discount, date by newest then id, and titles naturally', () => {
  const list = [game(1, 'witcher 10'), game(2, 'Witcher 2'), game(3, 'Age of Wonders'), game(4, 'Zelda')]
  list[2].created_at = '2026-12-17 10:00:00'
  const prices: Prices = {
    '1:steam': priced(100, 10), '1:gog': priced(100, 80), '2:steam': priced(100, 50),
    '3:steam': { status: 'error' }, '4:gog': { status: 'free' },
  }
  expect(sortedGames(list, prices, 'sales').map(g => g.id)).toEqual([1, 2, 4, 3])
  expect(sortedGames(list, prices, 'date').map(g => g.id)).toEqual([4, 2, 1, 3])
  expect(sortedGames(list, prices, 'alphabetical').map(g => g.id)).toEqual([3, 2, 1, 4])
  expect(list.map(g => g.id)).toEqual([1, 2, 3, 4])
  for (const p of [priced(500), { status: 'error' }, { status: 'unavailable' }, { status: 'free' }, undefined] as const) {
    expect(largestDiscount(list[0], { '1:steam': p })).toBe(0)
  }
})

test('auto-sync includes missing and six-hour-old prices, ignoring previous refresh failures', () => {
  const now = Date.now()
  const games = [game()]
  const prices: Prices = { '1:gog': { status: 'free', refresh_error: true } }
  expect(nextSync(games, prices)).toBeLessThanOrEqual(now)
  for (const offset of [0, 1]) {
    prices['1:steam'] = { status: 'free', checked_at: new Date(now - 6 * hour + offset).toISOString() }
    expect(nextSync(games, prices)).toBe(now + offset)
  }
})

describe('wishlist refresh lifecycle', () => {
  let scope = effectScope()
  function setup(prices: Awaited<ReturnType<typeof api.wishlist>>['prices'] = {}, auto_sync = false) {
    vi.spyOn(api, 'wishlist').mockResolvedValue({ games: [game()], prices, country: 'US', auto_sync })
    scope = effectScope()
    return scope.run(useWishlist)!
  }
  afterEach(() => {
    scope.stop()
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  test('updates age after 24 hours and hourly thereafter without making a request', async () => {
    vi.useFakeTimers()
    const checked = Date.now() - 24 * hour
    const refresh = vi.spyOn(api, 'prices')
    const state = setup({ '1:steam': { status: 'free', checked_at: new Date(checked).toISOString() } })
    await state.load()
    const label = () => staleLabel(checked, state.now.value)
    expect(label()).toBe('')
    expect(staleLabel(NaN, Date.now())).toBe('')
    await vi.advanceTimersByTimeAsync(1)
    expect(label()).toBe('Stale (24h)')
    await vi.advanceTimersByTimeAsync(hour - 1)
    expect(label()).toBe('Stale (25h)')
    expect(refresh).not.toHaveBeenCalled()
  })

  test('syncs automatically when prices reach six hours, without a failed-request loop', async () => {
    vi.useFakeTimers()
    const refresh = vi.spyOn(api, 'prices').mockRejectedValue(new Error('offline'))
    const state = setup({
      '1:steam': { status: 'free', checked_at: new Date().toISOString() },
      '1:gog': { status: 'error', refresh_error: true },
    }, true)
    await state.load()
    await vi.advanceTimersByTimeAsync(6 * hour - 1)
    expect(refresh).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1000)
    expect(refresh).toHaveBeenCalledExactlyOnceWith(true)
    expect(state.message.text).toBe('')
  })

  test('keeps cached offers on partial failure and ignores duplicate checks', async () => {
    const state = setup({ '1:gog': priced(2000) })
    await state.load()
    const price = vi.spyOn(api, 'price').mockResolvedValueOnce({ country: 'US', key: '1:steam', price: priced(500, 50) })
      .mockRejectedValue(new Error('offline'))
    await Promise.all([state.refreshGame(game()), state.refreshGame(game())])
    expect(price.mock.calls).toEqual([[1, 'steam'], [1, 'gog']])
    expect(state.prices.value).toEqual({
      '1:steam': priced(500, 50), '1:gog': { ...priced(2000), refresh_error: true },
    })
    await state.refreshGame(game())
    expect(state.prices.value['1:steam']).toEqual({ ...priced(500, 50), refresh_error: true })
    expect(state.pending.size).toBe(0)
  })

  test.each(['full', 'single'])('discards a pending %s refresh after a region change', async mode => {
    const state = setup()
    await state.load()
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    vi.spyOn(api, 'price').mockImplementation(async (id, store) => {
      await gate
      return { country: 'US', key: `${id}:${store}`, price: { status: 'free' } }
    })
    vi.spyOn(api, 'prices').mockImplementation(async () => {
      await gate
      return { country: 'US', prices: { '1:steam': priced(100) } }
    })
    const request = mode === 'full' ? state.refresh() : state.refreshGame(game())
    const settings = { country: 'DE', auto_sync: false }
    vi.spyOn(api, 'settings').mockResolvedValue(settings)
    vi.mocked(api.wishlist).mockResolvedValue({ ...settings, games: [game()], prices: {} })
    await state.saveSettings(settings)
    release()
    await request
    expect(state.prices.value).toEqual({})
    expect(state.refreshing.value).toBe(false)
    expect(state.message.text).toContain('Region changed.')
  })

  test('full refresh supersedes pending per-game requests', async () => {
    const state = setup()
    await state.load()
    let release!: () => void
    const gate = new Promise<void>(resolve => { release = resolve })
    vi.spyOn(api, 'price').mockImplementation(async (id, store) => {
      await gate
      return { country: 'US', key: `${id}:${store}`, price: { status: 'free' } }
    })
    vi.spyOn(api, 'prices').mockResolvedValue({ country: 'US', prices: { '1:steam': priced(100) } })
    const pending = state.refreshGame(game())
    await nextTick()
    expect(state.pending.size).toBe(2)
    await state.refresh()
    release()
    await pending
    expect(state.prices.value).toEqual({ '1:steam': priced(100) })
  })
})
