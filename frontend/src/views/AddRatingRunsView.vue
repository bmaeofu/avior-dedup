<script setup lang="ts">
import RunList from '../components/RunList.vue'
import { useCliRunFields } from '../composables/useCliRunFields'

const { columns, rowDetails } = useCliRunFields()
</script>

<template>
  <RunList
    module="add_rating"
    :columns="columns"
    :details="rowDetails"
  />
</template>
