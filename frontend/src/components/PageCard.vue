<script setup lang="ts">
/** The card every page puts its content in. */
defineProps<{
  title: string
  subtitle?: string
  error?: string | null
  message?: string | null
}>()
</script>

<template>
  <v-card>
    <div class="d-flex flex-wrap align-center ga-2 px-4 py-3">
      <div class="mr-auto">
        <v-card-title class="pa-0">{{ title }}</v-card-title>
        <div v-if="subtitle" class="text-body-2 text-medium-emphasis">{{ subtitle }}</div>
        <slot name="subtitle" />
      </div>
      <slot name="actions" />
    </div>
    <v-divider />
    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="message" type="info" variant="tonal" class="mb-3">{{ message }}</v-alert>
      <slot />
      <slot name="footer" />
    </v-card-text>
  </v-card>
</template>
