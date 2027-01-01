<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import StoredList from '../components/StoredList.vue'

const { t } = useI18n()
</script>

<template>
  <StoredList
    :title="t('nav.genres')"
    :subtitle="t('scraper.genres.subtitle')"
    :required="t('scraper.genres.required')"
    url="/api/scraper/genres"
    field="genres"
    :help="t('scraper.help.genresList')"
  />
</template>
