import type { components } from './schema'

type Schema = components['schemas']
export type Listing = Schema['Product']
export type Store = Listing['store']
export type Offer = Schema['Offer']
export type Game = Schema['Game']
export type Price = Schema['SinglePrice']['price']
export type Prices = Record<string, Price | undefined>
export type Session = Schema['SessionInfo']
export type Settings = Schema['Preferences']
export type ImportResult = Schema['ImportResult']
export type LibraryRecord = Schema['LibraryRecord']
export type LibraryMatch = Schema['LibraryMatch']
export type LibrarySnapshot = Schema['LibrarySnapshot']
export type LibraryImportResult = Schema['LibraryImportResult']
export const storeName: Record<Store, string> = { steam: 'Steam', gog: 'GOG', epic: 'Epic Games' }

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Something went wrong.'
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/${path}`, options)
  if (response.status === 401 && path !== 'login') window.dispatchEvent(new Event('session-expired'))
  const data = await response.json()
  if (!response.ok) throw new Error(data.error || 'Something went wrong.')
  return data
}

function post<T>(path: string, body: object) {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export const api = {
  session: () => request<Session>('session'),
  login: (username: string, password: string) => post('login', { username, password }),
  logout: () => post('logout', {}),
  wishlist: () => request<Schema['Wishlist']>('wishlist'),
  settings: (settings: Settings) => post<Settings>('settings', settings),
  prices: (automatic: boolean) =>
    request<Schema['PriceList']>(automatic ? 'prices?stale=21600' : 'prices'),
  price: (id: number, store: Store) =>
    request<Schema['SinglePrice']>(`prices/${id}/${store}`),
  search: (query: string) =>
    request<Schema['SearchResults']>(`search?q=${encodeURIComponent(query)}`),
  add: (item: Listing, candidates: Listing[]) =>
    post<Schema['Added']>('games', { ...item, candidates }),
  link: (id: number, item: Listing) => post(`games/${id}/offers`, item),
  remove: (id: number, store?: Store) =>
    request(store ? `games/${id}/offers/${store}` : `games/${id}`, { method: 'DELETE' }),
  import: (store: 'steam' | 'gog', source: string) => post<ImportResult>('import', { store, source }),
  library: () => request<LibrarySnapshot>('library'),
  importLibrary: (store: Store, titles: string, source: 'manual' | 'export', includeDlc: boolean) =>
    post<LibraryImportResult>('library/import', { store, titles, source,
      ...(store === 'gog' && source === 'export' && { include_dlc: includeDlc }) }),
  setLibraryMatch: (recordId: number, entryId: number, status: 'confirmed' | 'dismissed') =>
    post('library/matches', { record_id: recordId, entry_id: entryId, status }),
  removeLibraryMatch: (recordId: number, entryId: number) =>
    request(`library/matches/${recordId}/${entryId}`, { method: 'DELETE' }),
  mergeLibrary: (recordId: number, otherId: number) =>
    post(`library/merge/${recordId}/${otherId}`, {}),
  splitLibraryClaim: (claimId: number) => post(`library/claims/${claimId}/split`, {}),
  removeLibraryClaim: (claimId: number) =>
    request(`library/claims/${claimId}`, { method: 'DELETE' }),
}
