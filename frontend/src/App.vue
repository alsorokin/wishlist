<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { api, errorMessage, type Session } from './api'
import Wishlist from './Wishlist.vue'

const session = ref<Session>()
const username = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

function signedOut() {
  session.value = { hosted: true, username: null }
  password.value = ''
  username.value = ''
}

async function authenticate(action: 'login' | 'logout' | 'session') {
  busy.value = true
  error.value = ''
  try {
    if (action === 'logout') {
      await api.logout()
      signedOut()
    } else {
      if (action === 'login') await api.login(username.value, password.value)
      session.value = await api.session()
    }
  } catch (reason) {
    error.value = errorMessage(reason)
  } finally {
    password.value = ''
    busy.value = false
  }
}

onMounted(() => {
  window.addEventListener('session-expired', signedOut)
  void authenticate('session')
})
onUnmounted(() => window.removeEventListener('session-expired', signedOut))
</script>

<template>
  <main>
    <form v-if="session?.hosted && !session.username" class="login" @submit.prevent="authenticate('login')">
      <div class="eyebrow">✳ &nbsp; CHECKPOINT</div>
      <h1>Sign in</h1>
      <label for="username">Username</label>
      <input id="username" v-model="username" required autocomplete="username">
      <label for="password">Password</label>
      <input id="password" v-model="password" type="password" required autocomplete="current-password">
      <button class="primary" :disabled="busy">Sign in</button>
    </form>
    <template v-else-if="session">
      <div v-if="session.hosted" class="account">
        {{ session.username }}
        <button class="secondary" :disabled="busy" @click="authenticate('logout')">Sign out</button>
      </div>
      <Wishlist />
    </template>
    <p v-if="error" class="auth-error" role="alert">
      {{ error }}
      <button v-if="!session" class="small-button" @click="authenticate('session')">Retry</button>
    </p>
  </main>
  <footer><span>✳ &nbsp; CHECKPOINT</span><span>MADE FOR THE GAMES YOU CAN'T STOP THINKING ABOUT.</span></footer>
</template>

<style scoped>
.account { display: flex; align-items: center; justify-content: end; gap: 12px; padding-top: 18px }
.login { display: grid; gap: 12px; max-width: 340px; margin: 68px auto 30px }
.login input { min-width: 0 }
.auth-error { color: #ffaaa0; text-align: center; margin: 18px 0 }
</style>
