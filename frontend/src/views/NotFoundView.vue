<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

const router = useRouter()
const { t } = useI18n()
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">{{ t('notFound.title') }}</v-card-title>
      <v-card-subtitle>{{ t('notFound.subtitle') }}</v-card-subtitle>
    </v-card-item>
    <v-divider />
    <v-card-text>
      <p class="text-body-2">
        <code class="mr-1">{{ router.currentRoute.value.path }}</code>
        {{ t('notFound.text') }}
      </p>
    </v-card-text>
    <v-card-actions>
      <v-spacer />
      <v-btn color="primary" variant="tonal" prepend-icon="mdi-home" to="/">
        {{ t('notFound.home') }}
      </v-btn>
    </v-card-actions>
  </v-card>
</template>
