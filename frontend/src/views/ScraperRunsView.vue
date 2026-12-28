<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import RunList from '../components/RunList.vue'
import { useCliRunFields } from '../composables/useCliRunFields'

const { t } = useI18n()
const { columns, rowDetails } = useCliRunFields()
</script>

<template>
  <RunList
    module="scraper"
    :columns="columns"
    :details="rowDetails"
    :clear-hint="t('run.clear.hintScraper')"
  />
</template>
