<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import CliRunForm from '../components/CliRunForm.vue'
import HelpButton from '../components/HelpButton.vue'
import LoadState from '../components/LoadState.vue'
import { useIgnoredDirs } from '../composables/useIgnoredDirs'
import { readJson } from '../lib/api'
import type { NumberFlag, SwitchFlag } from '../lib/flags'

const { t } = useI18n()

const switches = computed<SwitchFlag[]>(() => [
  { flag: '--recursive', label: t('scraper.flags.recursive'), help: t('scraper.help.recursive') },
  { flag: '--skip-series', label: t('scraper.flags.skipSeries'), initial: true, help: t('scraper.help.skipSeries') },
  { flag: '--scan-all', label: t('scraper.flags.scanAll'), help: t('scraper.help.scanAll') },
  { flag: '--use-plot-similarity', label: t('scraper.flags.plotSimilarity'), initial: true, off: '--no-use-plot-similarity', help: t('scraper.help.plotSimilarity') },
  { flag: '--yearless-fallback', label: t('scraper.flags.yearless'), help: t('scraper.help.yearless') },
  { flag: '--delete-scrapefail-marker', label: t('scraper.flags.deleteMarker'), help: t('scraper.help.deleteMarker') },
  { flag: '--report-artwork', label: t('scraper.flags.reportArtwork'), help: t('scraper.help.reportArtwork') },
  { flag: '--mark-artwork-problems', label: t('scraper.flags.markArtwork'), help: t('scraper.help.markArtwork') },
  { flag: '--update-missing-artwork', label: t('scraper.flags.updateArtwork'), help: t('scraper.help.updateArtwork') },
  { flag: '--use-runtime-to-validate', label: t('scraper.flags.useRuntime'), help: t('scraper.help.useRuntime') },
])

const numbers = computed<NumberFlag[]>(() => [
  { flag: '--exclude-failed', label: t('scraper.flags.excludeFailed'), initial: '60', hint: t('scraper.excludeFailedHint'), help: t('scraper.help.excludeFailed') },
  { flag: '--runtime-upper-pct', label: t('scraper.flags.runtimeUpper'), initial: '10', help: t('scraper.help.runtimeUpper') },
  { flag: '--runtime-lower-pct-short', label: t('scraper.flags.runtimeShort'), initial: '30', hint: t('scraper.runtimeHint'), help: t('scraper.help.runtimeShort') },
  { flag: '--runtime-lower-pct-mid', label: t('scraper.flags.runtimeMid'), initial: '20', hint: t('scraper.runtimeHint'), help: t('scraper.help.runtimeMid') },
  { flag: '--runtime-lower-pct-long', label: t('scraper.flags.runtimeLong'), initial: '15', hint: t('scraper.runtimeHint'), help: t('scraper.help.runtimeLong') },
  { flag: '--low-score-threshold', label: t('scraper.flags.lowScore'), initial: '12', help: t('scraper.help.lowScore') },
  { flag: '--plot-llm-threshold', label: t('scraper.flags.plotLlm'), initial: '0.8', help: t('scraper.help.plotLlm') },
])

const { available: ignoredDirs, selected: selectedIgnored, loading, error: loadError, load: loadIgnoredDirs } =
  useIgnoredDirs(async () => (await readJson<{ dirs: string[] }>(await fetch('/api/scraper/ignored-dirs'))).dirs)

const more = computed(() =>
  selectedIgnored.value.length ? [`--ignored-dirs=${selectedIgnored.value.join(',')}`] : [])
</script>

<template>
  <!-- the ignored directories belong to every run, so it waits for them -->
  <CliRunForm
    module="scraper"
    :title="t('scraper.title')"
    :subtitle="t('scraper.subtitle')"
    :switches="switches"
    :numbers="numbers"
    :more="more"
    :waiting="loading"
    number-style="equals"
    default-output="scraper_output.txt"
  >
    <h3 class="mt-8">{{ t('nav.ignoredDirs') }}</h3>
    <LoadState :loading="loading" :loaded="false" :error="loadError" @retry="loadIgnoredDirs" />
    <v-select
      v-if="!loadError"
      v-model="selectedIgnored"
      :items="ignoredDirs"
      :label="t('scraper.ignoredDirs.select')"
      multiple
      chips
      hide-details="auto"
      :disabled="ignoredDirs.length === 0"
      :hint="ignoredDirs.length === 0 && !loading
        ? t('scraper.ignoredDirs.emptyHint', { page: t('nav.ignoredDirs') }) : undefined"
      persistent-hint
    >
      <template #append>
        <HelpButton :title="t('scraper.ignoredDirs.select')" :help="t('scraper.help.ignoredSelect')" />
      </template>
    </v-select>
  </CliRunForm>
</template>
