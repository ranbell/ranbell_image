<script setup>
/**
 * Which captions a saved sheet PNG carries: strength, LoRA, base model,
 * details (title, settings, prompt). The choice is remembered in the browser
 * and shared by every save button.
 */
import { useI18n } from 'vue-i18n'
import { CAPTIONS, saveCaptions } from '../lora/sheetPng.js'

const model = defineModel({ type: Array, required: true })
const { t } = useI18n()
const KEYS = { strength: 'capStrength', lora: 'capLora', model: 'capModel', details: 'capDetails' }

function toggle(c) {
  const next = model.value.includes(c) ? model.value.filter(x => x !== c) : [...model.value, c]
  model.value = CAPTIONS.filter(x => next.includes(x))
  saveCaptions(model.value)
}
</script>

<template>
  <span class="flex items-center gap-1 px-2 py-1 rounded-lg bg-gray-800 text-xs" :title="t('loraSheet.captionsHint')">
    <span class="text-gray-400">{{ t('loraSheet.captions') }}:</span>
    <label v-for="c in CAPTIONS" :key="c" class="flex items-center gap-0.5 cursor-pointer">
      <input type="checkbox" :checked="model.includes(c)" class="accent-amber-400" @change="toggle(c)">
      {{ t(`loraSheet.${KEYS[c]}`) }}
    </label>
  </span>
</template>
