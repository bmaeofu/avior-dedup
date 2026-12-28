<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import JobRunDetail from '../components/JobRunDetail.vue'

const route = useRoute()
const runId = computed(() => Number(route.params.id))
</script>

<template>
  <JobRunDetail module="searchmove" :run-id="runId" />
</template>
