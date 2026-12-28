<script setup lang="ts">
import ActiveRunNotice from '../components/ActiveRunNotice.vue'
import JobForm from '../components/JobForm.vue'
</script>

<template>
  <div>
    <ActiveRunNotice module="dedup" />
    <JobForm />
  </div>
</template>
