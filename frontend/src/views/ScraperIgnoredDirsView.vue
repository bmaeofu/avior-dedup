<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useScraper } from '../composables/useScraper'

const { loadIgnoredDirs, saveIgnoredDirs } = useScraper()

const text = ref('')
const count = ref(0)
const loading = ref(true)
const saving = ref(false)
const error = ref<string | null>(null)
const saved = ref(false)

function lines(): string[] {
  return text.value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

onMounted(async () => {
  try {
    const dirs = await loadIgnoredDirs()
    text.value = dirs.join('\n')
    count.value = dirs.length
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Ignorierte Verzeichnisse konnten nicht geladen werden.'
  } finally {
    loading.value = false
  }
})

async function save() {
  saving.value = true
  error.value = null
  saved.value = false
  try {
    const entries = lines()
    await saveIgnoredDirs(entries)
    text.value = entries.join('\n')
    count.value = entries.length
    saved.value = true
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Ignorierte Verzeichnisse konnten nicht gespeichert werden.'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Ignorierte Verzeichnisse</v-card-title>
      <v-card-subtitle>
        Verzeichnisnamen, die der Scraper überspringt. Die Auswahl pro Lauf erfolgt im Formular.
      </v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="saved" type="success" variant="tonal" class="mb-3">Gespeichert.</v-alert>

      <v-textarea
        v-model="text"
        label="Ein Eintrag pro Zeile"
        rows="14"
        density="compact"
        hide-details
        :loading="loading"
      />

      <div class="d-flex align-center mt-3">
        <span class="text-caption text-medium-emphasis">{{ count }} Einträge gespeichert</span>
        <v-spacer />
        <v-btn color="primary" variant="tonal" :loading="saving" @click="save">
          Speichern
        </v-btn>
      </div>
    </v-card-text>
  </v-card>
</template>
