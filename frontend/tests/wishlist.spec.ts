import { expect, test, type Page } from '@playwright/test'
import type { Game, Prices, Session } from '../src/api'
import { game, listing, priced } from './fixtures'

interface Call { method: string; path: string; body: unknown }
interface State {
  games: Game[]
  prices: Prices
  country: string
  auto_sync: boolean
}

async function start(page: Page, initial: Partial<State> = {},
  respond?: (call: Call, state: State) => unknown,
  session: Session = { hosted: false, username: null }) {
  const state: State = { games: [], prices: {}, country: 'US', auto_sync: false, ...initial }
  const calls: Call[] = []
  await page.route('**/api/**', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const call = { method: request.method(), path: url.pathname + url.search, body: request.postDataJSON() }
    calls.push(call)
    if (call.path === '/api/session') return route.fulfill({ json: session })
    if (call.path === '/api/wishlist') return route.fulfill({ json: state })
    const response = await respond?.(call, state)
    if (response instanceof Error) return route.fulfill({ status: 400, json: { error: response.message } })
    if (!response) throw new Error(`Unexpected ${call.method} ${call.path}`)
    await route.fulfill({ json: response })
  })
  await page.goto('/')
  return calls
}

test('GOG DLC can be added on retry without pasting the export again', async ({ page }) => {
  const titles = '{"owned":[10,20]}'
  let attempts = 0
  await start(page, {}, call => {
    if (call.path === '/api/library') return { games: [], matches: [] }
    if (call.path === '/api/library/import') {
      expect(call.body).toEqual({ store: 'gog', source: 'export', titles, include_dlc: attempts > 0 })
      attempts++
      return { added: 1, skipped: attempts - 1, excluded_dlc: attempts === 1 ? 1 : 0, failed: 0 }
    }
  })
  await page.locator('#open-library').click()
  const dialog = page.locator('#library-dialog')
  await dialog.locator('#library-store').selectOption('gog')
  await dialog.getByLabel('Source').selectOption('export')
  await dialog.locator('textarea').fill(titles)
  await dialog.getByText('Import owned games').click()
  await expect(dialog.getByRole('status')).toContainText('DLC skipped: 1')
  await expect(dialog.getByRole('alert')).toHaveCount(0)
  await dialog.getByRole('button', { name: 'Import', exact: true }).click()
  await expect(dialog.locator('textarea')).toHaveValue(titles)
  await dialog.getByLabel('Include DLC').check()
  await dialog.getByText('Import owned games').click()
  await expect(dialog.getByRole('status')).toHaveText('Added 1 · Already present: 1')
})

test('imports a library on mobile, reviews ownership and shows it in list mode', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  let imported = false
  let confirmed = false
  await start(page, { games: [game(1, 'Heavy Rain', ['steam'])], prices: { '1:steam': priced(1500, 25) } }, (call, state) => {
    if (call.path === '/api/library') return imported ? {
      games: [{ id: 42, title: 'Heavy Rain', claims: [{ id: 2, store: 'gog', source: 'manual', title: 'Heavy Rain' }] }],
      matches: [{ entry_id: 1, record_id: 42, title: 'Heavy Rain', status: confirmed ? 'confirmed' : 'pending' }],
    } : { games: [], matches: [] }
    if (call.path === '/api/library/import') {
      expect(call.body).toEqual({ store: 'gog', source: 'manual', titles: 'Heavy Rain' })
      imported = true
      return { added: 1, skipped: 0, excluded_dlc: 0, failed: 0 }
    }
    if (call.path === '/api/library/matches') {
      expect(call.body).toEqual({ record_id: 42, entry_id: 1, status: 'confirmed' })
      confirmed = true
      state.games[0].owned_stores = ['gog']
      return { ok: true }
    }
  })
  await expect(page.locator('.sale-label')).toHaveText('25% off!')
  await page.locator('#collection-library').click()
  const dialog = page.locator('#library-dialog')
  await dialog.locator('#library-store').selectOption('gog')
  const input = dialog.locator('textarea')
  await expect(input).toHaveCSS('background-color', 'rgb(32, 35, 45)')
  await input.fill('Heavy Rain')
  await dialog.getByText('Import owned games').click()
  await expect(dialog.getByRole('status')).toContainText('Added 1')
  await dialog.getByText('Review · 1').click()
  await expect(dialog.getByText(/Possible match/)).toContainText('Steam #10')
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true)
  await dialog.getByText('Confirm', { exact: true }).click()
  await expect(dialog.getByText('Nothing to review.')).toBeVisible()
  await dialog.getByLabel('Close').click()
  await expect(page.locator('.sale-label')).toHaveCount(0)
  await expect(page.locator('.offer .discount')).toHaveText('−25%')
  const badge = page.locator('.owned-stores')
  const cover = page.locator('.cover')
  const coverBox = await cover.boundingBox()
  expect(await badge.boundingBox()).toMatchObject({ x: coverBox!.x + 10, y: coverBox!.y + 10 })
  await expect(cover.evaluate(el => getComputedStyle(el, '::before').backgroundImage)).resolves.toContain('gradient')
  await page.locator('label:has(#view-list)').click()
  await expect(badge).toHaveText('Owned on GOG')
  await expect(badge).toHaveCSS('position', 'static')
  await expect(page.locator('.offer')).toHaveCount(1)
})

test('shows cached sales, age and best links, then refreshes just the selected game', async ({ page }) => {
  const checked_at = new Date(Date.now() - 27.5 * 3600000).toISOString()
  const cached = { ...priced(800, 60), checked_at, refresh_error: true, final_formatted: '$8.00 USD' }
  const calls = await start(page, { games: [game()], prices: {
    '1:steam': priced(1500, 25),
    '1:gog': cached,
  } }, call => {
    if (call.path === '/api/prices/1/steam') return { country: 'US', price: { status: 'free' } }
    if (call.path === '/api/prices/1/gog') return new Error('offline')
  })
  const best = page.locator('.offer.best')
  await expect(best.locator('.deal')).toHaveText('$8.00 on GOG ↗')
  await expect(best.locator('.original')).toHaveText('$20.00')
  await expect(best.locator('.discount')).toHaveText('−60%')
  await expect(best).toHaveAttribute('title', /^Last checked: .+/)
  await expect(best.locator('.price-meta')).toHaveText('Refresh failed · Stale (27h)')
  await expect(page.locator('.sale-label')).toHaveText('60% off!')
  for (const selector of ['.game-title-link', '.cover-link']) {
    await expect(page.locator(selector)).toHaveAttribute('href', 'https://example.com/gog')
  }
  expect(calls.map(c => c.path)).toEqual(['/api/session', '/api/wishlist'])
  const menu = page.locator('.card-menu summary')
  await menu.click()
  await page.keyboard.press('Escape')
  await expect(menu).toBeFocused()
  await expect(page.locator('[data-refresh-game]')).toBeHidden()
  await menu.click()
  await page.locator('h1:visible').click()
  await expect(page.locator('[data-refresh-game]')).toBeHidden()
  await menu.click()
  await page.locator('[data-refresh-game]').click()
  await expect(best.locator('.deal')).toHaveText('Free on Steam ↗')
  await expect(page.locator('.game-title-link')).toHaveAttribute('href', 'https://example.com/steam')
  await expect(page.locator('.price-meta')).toContainText('Refresh failed')
  expect(calls.slice(2).map(c => `${c.method} ${c.path}`).sort()).toEqual(['GET /api/prices/1/gog', 'GET /api/prices/1/steam'])
})

test('combines filters, counts discounted games once, and persists sorting and layout', async ({ page }) => {
  await start(page, { games: [game(), game(2, 'Rain World')], prices: {
    '1:steam': priced(1500, 25), '1:gog': priced(800, 60),
  } })
  const count = page.locator('#count')
  await expect(count).toHaveText('2 games · 1 on sale')
  await page.locator('#filter').fill(' ＨＥＡＶＹ  ra ')
  await expect(page.locator('h3')).toHaveText(['Heavy Rain'])
  await page.locator('#sale-only').check()
  await page.locator('#filter').fill('world')
  await expect(count).toHaveText('0 of 2 games')
  await expect(page.locator('#welcome')).toBeHidden()
  await page.locator('#clear-filter').click()
  await expect(page.locator('#filter')).toBeFocused()
  await expect(page.locator('#sale-only')).not.toBeChecked()
  await expect(page.locator('#no-matches')).toBeHidden()
  await page.getByText('List', { exact: true }).click()
  for (const [mode, first] of [['date', 'Rain World'], ['alphabetical', 'Heavy Rain'], ['sales', 'Heavy Rain']]) {
    await page.locator('#sort').selectOption(mode)
    await expect(page.locator('h3').first()).toHaveText(first)
    await page.reload()
    await expect(page.locator('#sort')).toHaveValue(mode)
    await expect(page.locator('#view-list')).toBeChecked()
    await expect(page.locator('h3').first()).toHaveText(first)
  }
  await page.evaluate(() => localStorage.setItem('wishlist-sort', 'invalid'))
  await page.reload()
  await expect(page.locator('#sort')).toHaveValue('sales')
  await page.addInitScript(() => {
    Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked') } })
  })
  await page.reload()
  await page.locator('#sort').selectOption('date')
  await expect(page.locator('h3').first()).toHaveText('Rain World')
  await expect(page.locator('#view-grid')).toBeChecked()
})

test('sends other candidates on add; links manually, changes region, unlinks and removes', async ({ page }) => {
  const selected = listing('steam')
  const other = listing('gog')
  const edition = listing('epic', 'Heavy Rain Deluxe')
  const calls = await start(page, {}, (call, state) => {
    switch (call.path) {
      case '/api/search?q=Heavy%20Rain': return { results: [other, selected, edition], errors: [] }
      case '/api/games':
        state.games = [game(1, 'Heavy Rain', ['steam'])]
        return { id: 1, link_failed: true }
      case '/api/games/1/offers':
        state.games = [game()]
        return {}
      case '/api/prices':
        return { country: state.country, prices: { '1:steam': priced(100) } }
      case '/api/settings':
        state.country = 'DE'
        return { country: 'DE' }
      case '/api/games/1/offers/gog':
        state.games = [game(1, 'Heavy Rain', ['steam'])]
        return {}
      case '/api/games/1':
        state.games = []
        return {}
    }
  })
  await page.locator('#open-search').click()
  await page.locator('#search-input').fill(' Heavy Rain ')
  await page.locator('#search-form button').click()
  await page.locator('[data-result="1"]').click()
  await expect(page.locator('#notice.error')).toContainText('could not be linked')
  await expect(page.locator('.price-subtle')).toHaveText('Select Refresh prices')
  expect(calls.filter(c => c.method === 'POST')).toEqual([
    { method: 'POST', path: '/api/games', body: { ...selected, candidates: [other, edition] } },
  ])
  const menu = page.locator('.card-menu summary')
  await menu.click()
  await page.locator('[data-link]').click()
  await expect(page.locator('.result small')).toHaveText(['GOG', 'Epic Games'])
  await page.locator('[data-result="0"]').click()
  await expect(page.locator('.offer')).toHaveCount(2)
  expect(calls.find(c => c.path === '/api/games/1/offers')).toMatchObject({ method: 'POST', body: other })
  expect(calls.filter(c => c.path.startsWith('/api/prices'))).toHaveLength(0)
  await page.locator('#refresh').click()
  await expect(page.locator('.price')).toHaveText('$1.00')
  await page.locator('#region summary').click()
  await page.locator('#country').fill('de')
  await page.locator('#country-form button').click()
  await expect(page.locator('#region-name')).toHaveText('Germany')
  await expect(page.locator('.price')).toHaveCount(0)
  expect(calls.filter(c => c.path.startsWith('/api/prices'))).toEqual([
    expect.objectContaining({ method: 'GET', path: '/api/prices' }),
  ])
  await menu.click()
  await page.locator('[data-unlink][data-store="gog"]').click()
  await expect(page.locator('.offer')).toHaveCount(1)
  await menu.click()
  page.once('dialog', dialog => dialog.accept())
  await page.locator('[data-remove]').click()
  await expect(page.locator('#welcome')).toBeVisible()
  expect(calls.filter(c => c.method === 'DELETE').map(c => c.path)).toEqual(['/api/games/1/offers/gog', '/api/games/1'])
})

test('imports GOG data, clears pasted values and reports partial failures without fetching prices', async ({ page }) => {
  const calls = await start(page, {}, call => {
    if (call.path === '/api/import') return {
      added: 2, linked: 1, store_linked: 4, match_failed: 1, skipped: 3, failed: 1, covers_updated: 2, cover_failed: 1,
    }
  })
  await page.locator('#open-import').click()
  await page.locator('#import-submit').click()
  await expect(page.locator('#import-status')).toHaveText('Enter your wishlist details first.')
  await page.locator('#import-store').selectOption('gog')
  await expect(page.locator('#steam-source')).toBeHidden()
  const source = '{"wishlist":{"123":true},"checksum":"example"}'
  await page.locator('#gog-source').fill(source)
  await page.locator('#import-submit').click()
  await expect(page.locator('#import-status')).toContainText('Added 2, linked 1 existing games, found 4 matching store listings, already present 3, unavailable 1')
  await expect(page.locator('#notice.error')).toContainText('1 store searches failed')
  await expect(page.locator('#gog-source')).toHaveValue('')
  await expect(page.locator('#import-submit')).toBeEnabled()
  expect(calls.filter(c => c.method === 'POST')).toEqual([{ method: 'POST', path: '/api/import', body: { store: 'gog', source } }])
  expect(calls.some(c => c.path.startsWith('/api/prices'))).toBe(false)
  await page.locator('#gog-source').fill(source)
  await page.keyboard.press('Escape')
  await page.locator('#open-import').click()
  await expect(page.locator('#gog-source')).toHaveValue('')
})

test('opted-in sync uses the stale price endpoint and shows checking state', async ({ page }) => {
  let finish!: () => void
  const pending = new Promise<void>(resolve => { finish = resolve })
  const calls = await start(page, { games: [game()], auto_sync: true }, async call => {
    if (call.path === '/api/prices?stale=21600') {
      await pending
      return { country: 'US', prices: { '1:steam': { status: 'free' }, '1:gog': { status: 'error' } } }
    }
  })
  await expect(page.locator('#refresh')).toBeDisabled()
  await expect(page.locator('.price-subtle')).toHaveText(['Checking price…', 'Checking price…'])
  finish()
  await expect(page.locator('.price')).toHaveText('Free')
  await expect(page.locator('.price-subtle')).toHaveText('Couldn’t load price')
  await expect(page.locator('#refresh')).toBeEnabled()
  expect(calls.at(-1)).toMatchObject({ method: 'GET', path: '/api/prices?stale=21600' })
})

test('hosted login gates the wishlist, handles rejected credentials, and signs out', async ({ page }) => {
  const session: Session = { hosted: true, username: null }
  const calls = await start(page, { games: [game()] }, call => {
    if (call.path === '/api/login') {
      if ((call.body as { password: string }).password !== 'test') return new Error('Invalid credentials')
      session.username = 'player'
      return {}
    }
    if (call.path === '/api/logout') {
      session.username = null
      return {}
    }
  }, session)
  await page.getByLabel('Username').fill('player')
  await page.getByLabel('Password').fill('wrong')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Invalid credentials')
  expect(calls.some(c => c.path === '/api/wishlist')).toBe(false)
  await page.getByLabel('Password').fill('test')
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page.locator('h3')).toHaveText('Heavy Rain')
  expect(calls.filter(c => c.path === '/api/login').at(-1)).toMatchObject({
    method: 'POST', body: { username: 'player', password: 'test' },
  })
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByLabel('Username')).toBeVisible()
  await expect(page.locator('.card')).toHaveCount(0)
  expect(calls.at(-1)).toEqual({ method: 'POST', path: '/api/logout', body: {} })
})
