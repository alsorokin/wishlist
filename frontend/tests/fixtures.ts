import type { Game, Listing, Price, Store } from '../src/api'

export function listing(store: Store, title = 'Heavy Rain'): Listing {
  return { store, product_id: '10', title, image: '', slug: 'game' }
}

export function game(id = 1, title = 'Heavy Rain', stores: Store[] = ['steam', 'gog']): Game {
  return {
    id, title, image: '', created_at: '2026-12-18 10:00:00',
    offers: stores.map(store => ({ store, product_id: '10', url: `https://example.com/${store}` })),
  }
}

export function priced(final: number, discount = 0, currency = 'USD'): Price {
  return { status: 'priced', final, discount, currency, initial: 2000 }
}
