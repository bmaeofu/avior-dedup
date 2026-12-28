<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import CliRunForm from '../components/CliRunForm.vue'
import type { NumberFlag, SwitchFlag } from '../lib/flags'

const { t } = useI18n()

const switches = computed<SwitchFlag[]>(() => [
  { flag: '--all-nfo-ok', label: t('addrating.flags.allNfoOk') },
  { flag: '--nfostatus-reset', label: t('addrating.flags.nfostatusReset') },
  { flag: '--print-score', label: t('addrating.flags.printScore'), initial: true },
  { flag: '--print-recognized-meta-data', label: t('addrating.flags.printMetaData') },
  { flag: '--print-change-reason', label: t('addrating.flags.printChangeReason') },
  { flag: '--use-plot-similarity', label: t('addrating.flags.plotSimilarity'), initial: true, off: '--no-use-plot-similarity' },
  { flag: '--write-plot-comparison-data', label: t('addrating.flags.writePlotData'), initial: true },
  { flag: '--enable-rescraping', label: t('addrating.flags.rescrape') },
  { flag: '--update-nfo', label: t('addrating.flags.updateNfo') },
  { flag: '--recursive', label: t('addrating.flags.recursive') },
  { flag: '--remove-ratings', label: t('addrating.flags.removeRatings') },
  { flag: '--remove-orphan-md', label: t('addrating.flags.removeOrphans') },
  { flag: '--yearless-fallback', label: t('addrating.flags.yearless') },
  { flag: '--multilevel-query', label: t('addrating.flags.multilevel'), requires: '--enable-rescraping' },
])

const numbers = computed<NumberFlag[]>(() => [
  { flag: '--max-days', label: t('addrating.flags.maxDays'), initial: '0' },
  { flag: '--max-days-plot', label: t('addrating.flags.maxDaysPlot'), initial: '60' },
  { flag: '--low-score-threshold', label: t('addrating.flags.lowScore'), initial: '12' },
  { flag: '--year-diff-threshold', label: t('addrating.flags.yearDiff'), initial: '2' },
  { flag: '--plot-min-words', label: t('addrating.flags.plotMinWords'), initial: '10' },
  { flag: '--plot-llm-threshold', label: t('addrating.flags.plotLlm'), initial: '0.8' },
  { flag: '--llm-candidate-min-score', label: t('addrating.flags.llmMinScore'), initial: '3' },
])
</script>

<template>
  <CliRunForm
    module="add_rating"
    :title="t('addrating.title')"
    :subtitle="t('addrating.subtitle')"
    :switches="switches"
    :numbers="numbers"
    number-style="separate"
    default-output="rating_output.txt"
  />
</template>
