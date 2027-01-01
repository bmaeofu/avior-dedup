<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import CliRunForm from '../components/CliRunForm.vue'
import type { NumberFlag, SwitchFlag } from '../lib/flags'

const { t } = useI18n()

const switches = computed<SwitchFlag[]>(() => [
  { flag: '--all-nfo-ok', label: t('addrating.flags.allNfoOk'), help: t('addrating.help.allNfoOk') },
  { flag: '--nfostatus-reset', label: t('addrating.flags.nfostatusReset'), help: t('addrating.help.nfostatusReset') },
  { flag: '--print-score', label: t('addrating.flags.printScore'), initial: true, help: t('addrating.help.printScore') },
  { flag: '--print-recognized-meta-data', label: t('addrating.flags.printMetaData'), help: t('addrating.help.printMetaData') },
  { flag: '--print-change-reason', label: t('addrating.flags.printChangeReason'), help: t('addrating.help.printChangeReason') },
  { flag: '--use-plot-similarity', label: t('addrating.flags.plotSimilarity'), initial: true, off: '--no-use-plot-similarity', help: t('addrating.help.plotSimilarity') },
  { flag: '--write-plot-comparison-data', label: t('addrating.flags.writePlotData'), initial: true, help: t('addrating.help.writePlotData') },
  { flag: '--enable-rescraping', label: t('addrating.flags.rescrape'), help: t('addrating.help.rescrape') },
  { flag: '--update-nfo', label: t('addrating.flags.updateNfo'), help: t('addrating.help.updateNfo') },
  { flag: '--recursive', label: t('addrating.flags.recursive'), help: t('addrating.help.recursive') },
  { flag: '--remove-ratings', label: t('addrating.flags.removeRatings'), help: t('addrating.help.removeRatings') },
  { flag: '--remove-orphan-md', label: t('addrating.flags.removeOrphans'), help: t('addrating.help.removeOrphans') },
  { flag: '--yearless-fallback', label: t('addrating.flags.yearless'), help: t('addrating.help.yearless') },
  { flag: '--multilevel-query', label: t('addrating.flags.multilevel'), requires: '--enable-rescraping', help: t('addrating.help.multilevel') },
])

const numbers = computed<NumberFlag[]>(() => [
  { flag: '--max-days', label: t('addrating.flags.maxDays'), initial: '0', help: t('addrating.help.maxDays') },
  { flag: '--max-days-plot', label: t('addrating.flags.maxDaysPlot'), initial: '60', help: t('addrating.help.maxDaysPlot') },
  { flag: '--low-score-threshold', label: t('addrating.flags.lowScore'), initial: '12', help: t('addrating.help.lowScore') },
  { flag: '--year-diff-threshold', label: t('addrating.flags.yearDiff'), initial: '2', help: t('addrating.help.yearDiff') },
  { flag: '--plot-min-words', label: t('addrating.flags.plotMinWords'), initial: '10', help: t('addrating.help.plotMinWords') },
  { flag: '--plot-llm-threshold', label: t('addrating.flags.plotLlm'), initial: '0.8', help: t('addrating.help.plotLlm') },
  { flag: '--llm-candidate-min-score', label: t('addrating.flags.llmMinScore'), initial: '3', help: t('addrating.help.llmMinScore') },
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
