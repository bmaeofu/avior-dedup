<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import RunDetail from '../components/RunDetail.vue'
import { useCliRunFields } from '../composables/useCliRunFields'

const route = useRoute()
const { pageDetails } = useCliRunFields()
const runId = computed(() => Number(route.params.id))
</script>

<template>
  <RunDetail module="add_rating" :run-id="runId" :details="pageDetails" />
</template>
