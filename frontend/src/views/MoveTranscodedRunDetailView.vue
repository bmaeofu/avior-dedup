<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import RunDetail from '../components/RunDetail.vue'
import { useTranscodedFields } from '../composables/useTranscodedFields'

const route = useRoute()
const { pageDetails } = useTranscodedFields()
const runId = computed(() => Number(route.params.id))
</script>

<template>
  <RunDetail module="move_transcoded" :run-id="runId" :details="pageDetails" />
</template>
