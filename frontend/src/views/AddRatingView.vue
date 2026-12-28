<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import AddRatingForm from '../components/AddRatingForm.vue'
import { useAddRating } from '../composables/useAddRating'
import { confirmStart } from '../lib/confirmRules'
import type { AddRatingInfo, AddRatingRequest } from '../types'

const router = useRouter()
const { start, loadInfo } = useAddRating()

const info = ref<AddRatingInfo | null>(null)
const error = ref<string | null>(null)
const starting = ref(false)

onMounted(async () => {
  try {
    info.value = await loadInfo()
  } catch {
    // Build/LLM info is optional; the form still works.
  }
})

async function handleStart(req: AddRatingRequest) {
  if (!(await confirmStart('add_rating', 'run', req))) return
  // the form's start button stays busy for the whole async start
  starting.value = true
  error.value = null
  try {
    const jobId = await start(req)
    router.push(`/addrating/runs/${jobId}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht gestartet werden.'
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <div>
    <v-card v-if="info" class="mb-4" variant="tonal">
      <v-card-text class="text-body-2">
        <span v-if="info.movie_nfo_lib">movie_nfo_lib: <code>{{ info.movie_nfo_lib }}</code></span>
        <span v-if="info.movie_nfo_lib" class="mx-2">·</span>
        <span>LLM-Modelle: <code>{{ info.llm_models }}</code></span>
      </v-card-text>
    </v-card>

    <v-alert v-if="error" type="error" variant="tonal" class="mb-4">{{ error }}</v-alert>

    <AddRatingForm :submitting="starting" @start="handleStart" />
  </div>
</template>
