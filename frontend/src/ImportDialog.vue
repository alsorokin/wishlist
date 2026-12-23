<script setup lang="ts">
import { ref, useTemplateRef } from 'vue'
import { api, errorMessage, type ImportResult } from './api'

const props = defineProps<{ reload: () => Promise<void> }>()
const emit = defineEmits<{ notice: [message: string, error: boolean] }>()
const dialog = useTemplateRef('dialog')
const store = ref<'steam' | 'gog'>('steam')
const steam = ref('')
const gog = ref('')
const status = ref('')
const importing = ref(false)

function open() {
  if (!importing.value) status.value = ''
  dialog.value?.showModal()
}

function summary(r: ImportResult) {
  return `Added ${r.added}, linked ${r.linked} existing games, found ${r.store_linked} matching store listings, already present ${r.skipped}, unavailable ${r.failed}.` +
    (r.covers_updated ? ` Updated ${r.covers_updated} GOG covers.` : '') +
    (r.cover_failed ? ` ${r.cover_failed} GOG covers could not be checked; re-import to retry.` : '') +
    (r.match_failed ? ` ${r.match_failed} store searches failed; re-import to retry.` : '') +
    (r.ambiguous_empty ? ' Steam returned no items: the wishlist may be empty or private.' : '')
}

async function submit() {
  const source = (store.value === 'steam' ? steam.value : gog.value).trim()
  if (!source) {
    status.value = 'Enter your wishlist details first.'
    return
  }
  importing.value = true
  status.value = 'Importing wishlist… This may take a while.'
  try {
    const result = await api.import(store.value, source)
    gog.value = ''
    const text = summary(result)
    status.value = text
    await props.reload()
    emit('notice', text, result.failed > 0 || result.cover_failed > 0 || result.match_failed > 0 || result.ambiguous_empty)
  } catch (error) {
    status.value = errorMessage(error)
    if (!dialog.value?.open) emit('notice', status.value, true)
  } finally {
    importing.value = false
  }
}

defineExpose({ open })
</script>

<template>
  <dialog id="import-dialog" ref="dialog" aria-labelledby="import-title" @close="gog = ''">
    <div class="dialog-heading">
      <div><div class="eyebrow muted">BRING YOUR GAMES ALONG</div><h2 id="import-title">Import wishlist</h2></div>
      <button id="close-import" class="icon-button" aria-label="Close" @click="dialog?.close()">×</button>
    </div>
    <p>Existing listings are skipped. Unique exact title matches in other stores are linked automatically, including on re-import; check that editions match.</p>
    <form id="import-form" @submit.prevent="submit">
      <label for="import-store">Store</label>
      <select id="import-store" v-model="store" @change="status = ''">
        <option value="steam">Steam</option><option value="gog">GOG</option>
      </select>
      <div id="import-steam" :hidden="store !== 'steam'">
        <p>Your Steam wishlist must be public. Enter your SteamID64 or Steam Community profile URL.</p>
        <label for="steam-source">SteamID64 or profile URL</label>
        <input id="steam-source" v-model="steam" autocomplete="off" placeholder="7656119…" maxlength="200">
      </div>
      <div id="import-gog" :hidden="store !== 'gog'">
        <p>Sign in to GOG in this browser, then <a href="https://embed.gog.com/user/wishlist.json" target="_blank" rel="noopener noreferrer">open your wishlist data</a>. Copy the entire page and paste it below. If you see an error, check that you are signed in to GOG.</p>
        <label for="gog-source">GOG wishlist JSON</label>
        <textarea id="gog-source" v-model="gog" rows="6" autocomplete="off" placeholder='{"wishlist": {...}, "checksum": "..."}' maxlength="524288"></textarea>
      </div>
      <button class="primary" id="import-submit" :disabled="importing">Import wishlist</button>
    </form>
    <div id="import-status" role="status" aria-live="polite">{{ status }}</div>
  </dialog>
</template>
