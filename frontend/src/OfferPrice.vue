<script setup lang="ts">
import { computed } from 'vue'
import { storeName, type Offer, type Price } from './api'
import { money, staleLabel } from './prices'

const props = defineProps<{
  offer: Offer
  price?: Price
  lowest: boolean
  pending: boolean
  now: number
}>()

const status = computed(() => {
  if (props.pending) return 'Checking price…'
  if (!props.price) return 'Select Refresh prices'
  if (props.price.status === 'error') return 'Couldn’t load price'
  if (props.price.status === 'unavailable') return 'Price unavailable'
  return ''
})
const checked = computed(() => Date.parse(props.price?.checked_at ?? ''))
const stale = computed(() => staleLabel(checked.value, props.now))
const title = computed(() => !props.pending && Number.isFinite(checked.value)
  ? `Last checked: ${new Date(checked.value).toLocaleString()}` : undefined)
</script>

<template>
  <div class="offer" :class="{ best: lowest && !pending }" :title="title">
    <a class="deal" :href="offer.url" target="_blank" rel="noopener noreferrer">
      <template v-if="!status && price">
        <span class="price">{{ price.status === 'priced' ? money(price.final, price.currency) : 'Free' }}</span> on
      </template>
      {{ storeName[offer.store] }} <span class="external">↗</span>
    </a>
    <span v-if="status" class="price-subtle">{{ status }}</span>
    <template v-else-if="price?.status === 'priced' && price.discount > 0">
      <span class="original">{{ money(price.initial, price.currency) }}</span>
      <span class="discount">−{{ price.discount }}%</span>
    </template>
    <span v-if="!pending && price && price.status !== 'error' && (price.refresh_error || stale)" class="price-meta">
      <template v-if="price.refresh_error">Refresh failed{{ stale ? ' · ' : '' }}</template>
      <span v-if="stale" class="price-stale" :data-checked-at="price.checked_at">{{ stale }}</span>
    </span>
  </div>
</template>
