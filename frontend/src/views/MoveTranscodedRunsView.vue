<script setup lang="ts">
import RunList from '../components/RunList.vue'
import { useTranscodedFields } from '../composables/useTranscodedFields'

const { columns, rowDetails } = useTranscodedFields()
</script>

<template>
  <RunList module="move_transcoded" :columns="columns" :details="rowDetails" />
</template>
