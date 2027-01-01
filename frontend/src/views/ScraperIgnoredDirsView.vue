<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import StoredList from '../components/StoredList.vue'

const { t } = useI18n()
</script>

<template>
  <StoredList
    :title="t('nav.ignoredDirs')"
    :subtitle="t('scraper.ignoredDirs.subtitle')"
    url="/api/scraper/ignored-dirs"
    field="dirs"
    :help="t('scraper.help.ignoredDirsList')"
  />
</template>
