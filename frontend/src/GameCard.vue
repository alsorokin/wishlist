<script setup lang="ts">
import { computed, useTemplateRef } from 'vue'
import { storeName, type Game, type Prices, type Store } from './api'
import { largestDiscount, rankedOffers } from './prices'
import OfferPrice from './OfferPrice.vue'

const props = defineProps<{
  game: Game
  prices: Prices
  refreshing: boolean
  pending: ReadonlyMap<string, symbol>
  now: number
}>()
defineEmits<{ refresh: []; link: []; remove: [store?: Store] }>()

const discount = computed(() => largestDiscount(props.game, props.prices))
const ranked = computed(() => rankedOffers(props.game, props.prices))
const topLink = computed(() => ranked.value.length
  ? { href: ranked.value[0].offer.url, target: '_blank', rel: 'noopener noreferrer' } : null)
const busy = computed(() => props.refreshing || ranked.value.some(entry => props.pending.has(entry.key)))
const menu = useTemplateRef('menu')

function closeMenu(focus = false) {
  if (!menu.value?.open) return
  menu.value.open = false
  if (focus) menu.value.querySelector('summary')?.focus()
}
</script>

<template>
  <article class="card">
    <component :is="topLink ? 'a' : 'div'" class="cover" :class="{ 'cover-link': topLink }" v-bind="topLink ?? {}">
      <img v-if="game.image?.startsWith('https://')" :src="game.image" alt="" loading="lazy">
      <div v-else class="image-placeholder">✳</div>
      <span v-if="discount" class="sale-label">{{ discount }}% off!</span>
    </component>
    <details ref="menu" class="card-menu" name="card-actions" @keydown.esc="closeMenu(true)">
      <summary :aria-label="`Actions for ${game.title}`">⋯</summary>
      <div @click="closeMenu()">
        <button :data-refresh-game="game.id" :disabled="busy" @click="$emit('refresh')">Refresh this game</button>
        <button v-if="game.offers.length < 3" :data-link="game.id" @click="$emit('link')">Link a listing</button>
        <template v-if="game.offers.length > 1">
          <button v-for="{ store } in game.offers" :key="store" :data-unlink="game.id" :data-store="store"
            @click="$emit('remove', store)">Unlink {{ storeName[store] }} listing</button>
        </template>
        <button :data-remove="game.id" @click="$emit('remove')">Remove from wishlist</button>
      </div>
    </details>
    <div class="card-body">
      <a v-if="topLink" class="game-title-link" v-bind="topLink"><h3>{{ game.title }}</h3></a>
      <h3 v-else>{{ game.title }}</h3>
      <div class="offers">
        <OfferPrice v-for="entry in ranked" :key="entry.key" :price="entry.price" :offer="entry.offer"
          :lowest="entry.lowest" :now="now" :pending="refreshing || pending.has(entry.key)" />
      </div>
    </div>
  </article>
</template>
