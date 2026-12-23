<script setup lang="ts">
import { nextTick, ref, useTemplateRef } from 'vue'
import { api, errorMessage, storeName, type Game, type Listing } from './api'

const props = defineProps<{ reload: () => Promise<void> }>()
const emit = defineEmits<{ warning: [message: string] }>()
const dialog = useTemplateRef('dialog')
const input = useTemplateRef('input')
const target = ref<Game>()
const query = ref('')
const results = ref<Listing[]>([])
const status = ref('')
const saving = ref(false)
let version = 0

async function open(game?: Game) {
  ++version
  target.value = game
  query.value = game?.title ?? ''
  results.value = []
  status.value = ''
  await nextTick()
  dialog.value?.showModal()
  input.value?.focus()
  if (game) input.value?.form?.requestSubmit()
}

async function search() {
  const request = ++version
  results.value = []
  status.value = 'Searching all stores…'
  try {
    const data = await api.search(query.value.trim())
    if (request !== version) return
    results.value = data.results.filter(item => !target.value?.offers.some(offer => offer.store === item.store))
    status.value = data.errors.length
      ? `Couldn’t search ${data.errors.map(store => storeName[store]).join(' and ')}. Please try again.`
      : results.value.length ? `${results.value.length} results` : 'No results found. Try another search.'
  } catch (error) {
    if (request === version) status.value = errorMessage(error)
  }
}

async function select(item: Listing) {
  const request = version
  saving.value = true
  try {
    let warning = false
    if (target.value) await api.link(target.value.id, item)
    else {
      const created = await api.add(item, results.value.filter(other => other !== item))
      warning = created.link_failed
    }
    if (request === version) dialog.value?.close()
    await props.reload()
    if (warning) emit('warning', 'Game added, but the matching listing could not be linked.')
  } catch (error) {
    if (request === version && dialog.value?.open) status.value = errorMessage(error)
    else emit('warning', errorMessage(error))
  } finally {
    saving.value = false
  }
}

defineExpose({ open })
</script>

<template>
  <dialog ref="dialog" id="search-dialog" aria-labelledby="dialog-title">
    <div class="dialog-heading">
      <div>
        <div class="eyebrow muted">FIND YOUR NEXT FAVORITE</div>
        <h2 id="dialog-title">{{ target ? 'Link a listing' : 'Add a game' }}</h2>
      </div>
      <button id="close-search" class="icon-button" aria-label="Close" @click="dialog?.close()">×</button>
    </div>
    <p id="dialog-description">{{ target ? `Choose the matching store edition for “${target.title}”.` :
      'Search Steam, GOG, and Epic Games. Exact title matches are linked automatically; you can also link editions manually.' }}</p>
    <form id="search-form" @submit.prevent="search">
      <input id="search-input" ref="input" v-model="query" placeholder="Search for a game..." minlength="2"
        maxlength="100" required autocomplete="off" aria-label="Game title">
      <button class="primary">Search</button>
    </form>
    <div id="search-status" role="status" aria-live="polite">{{ status }}</div>
    <div id="results">
      <div v-for="(item, index) in results" :key="index" class="result">
        <img v-if="item.image?.startsWith('https://')" :src="item.image" alt="">
        <div v-else class="result-placeholder">✳</div>
        <div><strong>{{ item.title }}</strong><small>{{ storeName[item.store] }}</small></div>
        <button class="small-button" :data-result="index" :disabled="saving" @click="select(item)">
          {{ target ? 'Link' : 'Add' }} ＋
        </button>
      </div>
    </div>
  </dialog>
</template>
