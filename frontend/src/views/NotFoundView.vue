<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Seite nicht gefunden</v-card-title>
      <v-card-subtitle>Die aufgerufene Adresse existiert nicht.</v-card-subtitle>
    </v-card-item>
    <v-divider />
    <v-card-text>
      <p class="text-body-2">
        <code class="mr-1">{{ router.currentRoute.value.path }}</code>
        gehört zu keiner Ansicht dieser Anwendung.
      </p>
    </v-card-text>
    <v-card-actions>
      <v-spacer />
      <v-btn color="primary" variant="tonal" prepend-icon="mdi-home" to="/">
        Zur Startseite
      </v-btn>
    </v-card-actions>
  </v-card>
</template>
