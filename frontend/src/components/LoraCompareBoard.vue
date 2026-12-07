<script setup>
/**
 * Pinned sheet pictures side by side, large. Zoom (wheel, at the cursor) and
 * pan (drag) move every picture together, so the same hand or the same
 * background corner is under the eye in all of them. Double-click resets.
 *
 * Two sources: a sheet's pins (``source: 'sheet'``, items carry sheet_id and
 * key) and the gallery's selection (``'gallery'``, any pictures; the PNG is
 * captioned from each picture's own graph).
 */
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import LoraPngCaptions from './LoraPngCaptions.vue'
import { readCaptions, downloadPng } from '../lora/sheetPng.js'

const props = defineProps({
  items: { type: Array, required: true },   // [{ sha256, label, sheet_id, key, w, h }]
  source: { type: String, default: 'sheet' },  // 'sheet' | 'gallery'
})
const emit = defineEmits(['remove', 'clear', 'close', 'toast'])
const { t } = useI18n()

const view = ref({ s: 1, x: 0, y: 0 })
let drag = null

// Each picture's own size, measured when it loads (gallery items come
// without one).
const dims = ref({})
function onLoad(e, it) {
  const { naturalWidth: w, naturalHeight: h } = e.target
  if (w && h) dims.value = { ...dims.value, [it.sha256]: { w, h } }
}
// Mostly tall pictures sit side by side; mostly wide ones stack.
const stacked = computed(() => {
  const wide = props.items.filter(i => {
    const d = dims.value[i.sha256] || {}
    return (i.w || d.w || 1) > (i.h || d.h || 1)
  }).length
  return wide > props.items.length / 2
})
const transform = computed(() => `translate(${view.value.x}px, ${view.value.y}px) scale(${view.value.s})`)

function onWheel(e) {
  const rect = e.currentTarget.getBoundingClientRect()
  const px = e.clientX - rect.left, py = e.clientY - rect.top
  const { s, x, y } = view.value
  const ns = Math.min(16, Math.max(1, s * (e.deltaY < 0 ? 1.15 : 1 / 1.15)))
  if (ns === 1) { view.value = { s: 1, x: 0, y: 0 }; return }
  view.value = { s: ns, x: px - (px - x) * (ns / s), y: py - (py - y) * (ns / s) }
}
function onDown(e) {
  if (e.button !== 0) return
  drag = { x: e.clientX, y: e.clientY, vx: view.value.x, vy: view.value.y }
  e.currentTarget.setPointerCapture?.(e.pointerId)
}
function onMove(e) {
  if (!drag) return
  view.value = { ...view.value, x: drag.vx + e.clientX - drag.x, y: drag.vy + e.clientY - drag.y }
}
function onUp() { drag = null }
function reset() { view.value = { s: 1, x: 0, y: 0 } }

// Save the pinned pictures side by side as one PNG, captioned as chosen.
const captions = ref(readCaptions())
const saving = ref(false)
const savable = computed(() => props.source === 'gallery' ? props.items : props.items.filter(i => i.sheet_id && i.key))
async function savePng() {
  saving.value = true
  try {
    if (props.source === 'gallery') {
      await downloadPng('/api/lora/compare.png',
        { sha256s: savable.value.map(i => i.sha256), captions: captions.value },
        `compare_${savable.value.length}.png`)
    } else {
      await downloadPng('/api/lora/sheets/pins.png',
        { items: savable.value.map(i => ({ sheet_id: i.sheet_id, key: i.key })), captions: captions.value },
        `lora_pins_${savable.value.length}.png`)
    }
  } catch (e) { emit('toast', { msg: e.message, type: 'error' }) } finally { saving.value = false }
}
</script>

<template>
  <section class="flex-1 min-w-0 flex flex-col min-h-0">
    <div class="p-4 pr-14 border-b border-gray-800 flex flex-wrap items-center gap-2">
      <h4 class="font-semibold">{{ source === 'gallery' ? t('compare.title', { n: items.length }) : `📌 ${t('loraSheet.boardTitle', { n: items.length })}` }}</h4>
      <span class="text-[11px] text-gray-500">{{ t('loraSheet.boardHelp') }}</span>
      <span v-if="view.s > 1" class="text-[11px] text-sky-300 font-mono">×{{ view.s.toFixed(1) }}</span>
      <div class="ml-auto flex flex-wrap gap-1.5">
        <LoraPngCaptions v-if="savable.length" v-model="captions" />
        <button v-if="savable.length" type="button" :disabled="saving" @click="savePng"
          class="px-2.5 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-xs">⬇ {{ t('loraSheet.savePng') }}</button>
        <button type="button" @click="reset" class="px-2.5 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-xs">{{ t('loraSheet.boardFit') }}</button>
        <button type="button" @click="emit('clear')" class="px-2.5 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-xs">{{ t('loraSheet.boardClear') }}</button>
        <button type="button" @click="emit('close')" class="px-2.5 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-xs">{{ t('loraSheet.stackClose') }}</button>
      </div>
    </div>
    <p v-if="!items.length" class="p-6 text-sm text-gray-500">{{ t('loraSheet.boardEmpty') }}</p>
    <div v-else class="flex-1 min-h-0 p-3 flex gap-2" :class="stacked ? 'flex-col' : 'flex-row'">
      <figure v-for="it in items" :key="it.sha256" class="flex-1 min-w-0 min-h-0 flex flex-col gap-1">
        <figcaption class="flex items-center gap-1 text-[11px] text-amber-200">
          <span class="truncate" :title="it.label">{{ it.label }}</span>
          <button type="button" class="ml-auto text-gray-500 hover:text-red-300 shrink-0" :aria-label="t('loraSheet.unpin')"
            @click="emit('remove', it)">✕</button>
        </figcaption>
        <div class="flex-1 min-h-0 overflow-hidden rounded-lg bg-black cursor-grab active:cursor-grabbing select-none touch-none"
          @wheel.prevent="onWheel" @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointercancel="onUp"
          @dblclick="reset">
          <img :src="`/api/originals/${it.sha256}`" draggable="false" @load="onLoad($event, it)" @error="emit('remove', it)"
            class="w-full h-full object-contain origin-top-left" :style="{ transform }" />
        </div>
      </figure>
    </div>
  </section>
</template>
