<script setup lang="ts">
import { useJob } from '../composables/useJob'
import { confirmStart } from '../lib/confirmRules'
import type { JobRequest } from '../types'
import JobForm from '../components/JobForm.vue'
import ProgressPanel from '../components/ProgressPanel.vue'
import ResultsPanel from '../components/ResultsPanel.vue'

const { state, progress, result, error, isRunning, reconnecting, cancelFailed, startJob, cancelJob, reset } = useJob()

async function handleStart(request: JobRequest) {
  if (!(await confirmStart('dedup', request.mode, request))) return
  startJob(request)
}
</script>

<template>
  <div>
    <JobForm
      v-if="state === 'idle'"
      @start="handleStart"
    />

    <ProgressPanel
      v-else-if="isRunning"
      :progress="progress"
      :state="state"
      :reconnecting="reconnecting"
      :cancel-failed="cancelFailed"
      @cancel="cancelJob"
    />

    <ResultsPanel
      v-else-if="state === 'completed' && result"
      :result="result"
      :error="error"
      @new-job="reset"
    />

    <!-- completed but no result was stored (e.g. zero groups found) -->
    <v-card v-else-if="state === 'completed'">
      <v-card-text>
        <v-alert type="info" variant="tonal">
          The run completed without a stored result.
        </v-alert>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn color="primary" prepend-icon="mdi-reload" @click="reset">New Job</v-btn>
      </v-card-actions>
    </v-card>

    <v-card v-else-if="state === 'failed'">
      <v-card-text>
        <v-alert type="error" variant="tonal">
          {{ error || 'Job failed' }}
        </v-alert>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn color="primary" prepend-icon="mdi-reload" @click="reset">New Job</v-btn>
      </v-card-actions>
    </v-card>

    <v-card v-else-if="state === 'cancelled'">
      <v-card-text>
        <v-alert type="warning" variant="tonal">Job was cancelled.</v-alert>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn color="primary" prepend-icon="mdi-reload" @click="reset">New Job</v-btn>
      </v-card-actions>
    </v-card>
  </div>
</template>
