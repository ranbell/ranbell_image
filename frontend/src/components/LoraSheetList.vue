<script setup>
/**
 * The LoRA sheets, searchable, filtered and grouped (by day, LoRA folder,
 * LoRA or base model). Ticking two or more offers to stack them, or to delete
 * them together.
 *
 * Built for a thousand sheets: the newest three groups start open and the
 * rest folded, each open group shows 50 at a time, and filters (period,
 * model, LoRA folder, bucket, state) narrow the list. Filters, grouping and
 * folded groups are remembered in this browser.
 */
import { ref, computed, watch, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  sheets: { type: Array, required: true },
  currentId: { type: String, default: '' },
  selected: { type: Array, default: () => [] },
})
const emit = defineEmits(['open', 'new', 'compare', 'delete-many', 'update:selected'])
const { t, locale } = useI18n()

const LS_KEY = 'ranbell.loraSheet.list'
const GROUPS = ['day', 'folder', 'lora', 'model']
const PERIODS = ['today', '7', '30', 'all']
const OPEN_GROUPS = 3   // newest groups open by default
const PAGE = 50         // rows shown per open group, then "show more"
const DAY = 86400

function readState() {
  try { return JSON.parse(localStorage.getItem(LS_KEY) || '{}') || {} } catch { return {} }
}
const saved = readState()
const query = ref('')
const groupBy = ref(GROUPS.includes(saved.groupBy) ? saved.groupBy : 'day')
const filters = ref({ period: '30', model: '', folder: '', bucket: '', state: '', ...(saved.filters || {}) })
// Groups the Showrunner opened or folded by hand, per grouping: { key: true|false }.
const opened = ref(saved.opened || {})
const shown = ref({})   // group key -> rows shown
const confirmDelete = ref(false)
const buckets = ref([])

watch([groupBy, filters, opened], () => {
  try {
    localStorage.setItem(LS_KEY, JSON.stringify({
      groupBy: groupBy.value, filters: filters.value, opened: opened.value,
    }))
  } catch {}
}, { deep: true })

onMounted(async () => {
  try {
    const r = await fetch('/api/lora/buckets')
    if (r.ok) buckets.value = (await r.json()).buckets || []
  } catch {}
})

const folderOf = d => d || '—'
const models = computed(() => [...new Set(props.sheets.map(s => s.unet).filter(Boolean))].sort())
const folders = computed(() => [...new Set(props.sheets.flatMap(s => (s.lora_dirs || []).map(folderOf)))].sort())
const bucketNames = computed(() => {
  const names = new Map(buckets.value.map(b => [b.id, b.name]))
  const ids = [...new Set(props.sheets.map(s => s.bucket_id).filter(Boolean))]
  return ids.map(id => ({ id, name: names.get(id) || id.slice(0, 8) })).sort((a, b) => a.name.localeCompare(b.name))
})
// A filter whose value no sheet has any more (deleted, renamed) is let go.
watch([models, folders, bucketNames], () => {
  const f = filters.value
  if (f.model && !models.value.includes(f.model)) f.model = ''
  if (f.folder && !folders.value.includes(f.folder)) f.folder = ''
  if (f.bucket && props.sheets.length && !bucketNames.value.some(b => b.id === f.bucket)) f.bucket = ''
})

function since(period) {
  if (period === 'all') return 0
  const now = new Date()
  const midnight = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000
  return period === 'today' ? midnight : midnight - (Number(period) - 1) * DAY
}

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  const f = filters.value
  const from = since(f.period)
  return props.sheets.filter(s =>
    (s.created_at || 0) >= from
    && (!f.model || s.unet === f.model)
    && (!f.folder || (s.lora_dirs || []).map(folderOf).includes(f.folder))
    && (!f.bucket || s.bucket_id === f.bucket)
    && (!f.state || (f.state === 'drawing' ? s.drawing : s.errors > 0))
    && (!q || [s.name, s.unet, s.prompt, ...(s.loras || [])].some(v => (v || '').toLowerCase().includes(q))))
})
const filtering = computed(() => {
  const f = filters.value
  return f.period !== 'all' || f.model || f.folder || f.bucket || f.state || query.value.trim()
})
function clearFilters() {
  filters.value = { period: 'all', model: '', folder: '', bucket: '', state: '' }
  query.value = ''
}

function dayOf(ts) {
  const d = new Date((ts || 0) * 1000)
  return d.toLocaleDateString(locale.value, { year: 'numeric', month: 'short', day: 'numeric', weekday: 'short' })
}
function keyOf(s) {
  // A sheet with several LoRAs is listed under the first; the rest are in its name.
  if (groupBy.value === 'model') return s.unet || '—'
  if (groupBy.value === 'day') return dayOf(s.created_at)
  if (groupBy.value === 'folder') return folderOf((s.lora_dirs || [])[0])
  return s.loras?.[0] || '—'
}
// Sheets come newest first, so groups come in order of their newest sheet.
const groups = computed(() => {
  const out = new Map()
  for (const s of filtered.value) {
    const k = keyOf(s)
    if (!out.has(k)) out.set(k, [])
    out.get(k).push(s)
  }
  return [...out.entries()]
})

const mine = computed(() => opened.value[groupBy.value] || {})
const currentKey = computed(() => {
  const s = props.sheets.find(x => x.id === props.currentId)
  return s ? keyOf(s) : null
})
function isOpen(k, i) {
  if (k in mine.value) return mine.value[k]
  return i < OPEN_GROUPS || k === currentKey.value
}
function toggleGroup(k, i) {
  opened.value = { ...opened.value, [groupBy.value]: { ...mine.value, [k]: !isOpen(k, i) } }
}
function setGroup(g) { groupBy.value = g }
const rowsOf = (k, list) => list.slice(0, shown.value[k] || PAGE)
function showMore(k) { shown.value = { ...shown.value, [k]: (shown.value[k] || PAGE) + PAGE } }

function toggle(id) {
  const sel = props.selected.includes(id) ? props.selected.filter(x => x !== id) : [...props.selected, id]
  confirmDelete.value = false
  emit('update:selected', sel)
}
function deleteMany() {
  if (!confirmDelete.value) { confirmDelete.value = true; return }
  confirmDelete.value = false
  emit('delete-many', [...props.selected])
}
const seedTail = s => String(s.seed ?? '').slice(-4)
</script>

<template>
  <aside class="w-full md:w-72 shrink-0 border-b md:border-b-0 md:border-r border-gray-800 p-3 flex flex-col gap-2 min-h-0 max-h-[40vh] md:max-h-none">
    <h3 id="lora-sheet-title" class="font-bold text-amber-200">{{ t('loraSheet.title') }}</h3>
    <p class="text-[11px] text-gray-500 leading-snug">{{ t('loraSheet.subtitle') }}</p>
    <button type="button" @click="emit('new')"
      class="px-2 py-1.5 rounded-lg bg-amber-700/70 hover:bg-amber-600 text-xs">＋ {{ t('loraSheet.new') }}</button>

    <input v-model="query" type="search" :placeholder="t('loraSheet.search')"
      class="px-2 py-1 rounded-lg bg-gray-900 border border-gray-700 text-xs" />
    <div class="flex flex-wrap gap-1 text-[10px]">
      <select v-model="filters.period" :aria-label="t('loraSheet.listFilter.period')"
        class="flex-1 min-w-0 px-1 py-0.5 rounded-md bg-gray-900 border border-gray-700">
        <option v-for="p in PERIODS" :key="p" :value="p">{{ t(`loraSheet.listFilter.periods.${p}`) }}</option>
      </select>
      <select v-model="filters.state" :aria-label="t('loraSheet.listFilter.state')"
        class="flex-1 min-w-0 px-1 py-0.5 rounded-md bg-gray-900 border border-gray-700">
        <option value="">{{ t('loraSheet.listFilter.anyState') }}</option>
        <option value="drawing">{{ t('loraSheet.listFilter.drawing') }}</option>
        <option value="errors">{{ t('loraSheet.listFilter.errors') }}</option>
      </select>
      <select v-model="filters.model" :aria-label="t('loraSheet.listFilter.model')"
        class="w-full px-1 py-0.5 rounded-md bg-gray-900 border border-gray-700">
        <option value="">{{ t('loraSheet.listFilter.anyModel') }}</option>
        <option v-for="m in models" :key="m" :value="m">{{ m }}</option>
      </select>
      <select v-model="filters.folder" :aria-label="t('loraSheet.listFilter.folder')"
        class="w-full px-1 py-0.5 rounded-md bg-gray-900 border border-gray-700">
        <option value="">{{ t('loraSheet.listFilter.anyFolder') }}</option>
        <option v-for="d in folders" :key="d" :value="d">{{ d }}</option>
      </select>
      <select v-if="bucketNames.length" v-model="filters.bucket" :aria-label="t('loraSheet.listFilter.bucket')"
        class="w-full px-1 py-0.5 rounded-md bg-gray-900 border border-gray-700">
        <option value="">{{ t('loraSheet.listFilter.anyBucket') }}</option>
        <option v-for="b in bucketNames" :key="b.id" :value="b.id">{{ b.name }}</option>
      </select>
    </div>
    <div class="flex items-center gap-2 text-[10px] text-gray-500">
      <span>{{ t('loraSheet.listFilter.count', { n: filtered.length, total: sheets.length }) }}</span>
      <button v-if="filtering" type="button" class="ml-auto hover:text-gray-200" @click="clearFilters">
        {{ t('loraSheet.listFilter.clear') }}</button>
    </div>
    <div class="flex gap-1 text-[10px]">
      <button v-for="g in GROUPS" :key="g" type="button" @click="setGroup(g)"
        class="flex-1 px-1.5 py-0.5 rounded-md"
        :class="groupBy === g ? 'bg-amber-800/60 text-amber-100' : 'bg-gray-900 text-gray-400 hover:bg-gray-800'">
        {{ t(`loraSheet.groupBy.${g}`) }}</button>
    </div>

    <div v-if="selected.length" class="flex flex-wrap items-center gap-1.5 text-[11px] p-1.5 rounded-lg bg-gray-900">
      <span class="text-gray-400">{{ t('loraSheet.selected', { n: selected.length }) }}</span>
      <button v-if="selected.length >= 2" type="button" @click="emit('compare')"
        class="px-2 py-0.5 rounded-md bg-sky-700 hover:bg-sky-600 text-white">⇅ {{ t('loraSheet.stackCompare', { n: selected.length }) }}</button>
      <button type="button" @click="deleteMany" class="px-2 py-0.5 rounded-md"
        :class="confirmDelete ? 'bg-red-700 text-white' : 'bg-gray-800 hover:bg-gray-700'">
        {{ confirmDelete ? t('loraSheet.confirmDeleteMany', { n: selected.length }) : t('loraSheet.delete') }}</button>
      <button type="button" class="ml-auto text-gray-500 hover:text-gray-200"
        @click="emit('update:selected', []); confirmDelete = false">{{ t('loraSheet.clearSelection') }}</button>
    </div>

    <div class="flex-1 overflow-y-auto min-h-0 flex flex-col gap-1">
      <p v-if="!filtered.length" class="text-[11px] text-gray-500 p-2">{{ t('loraSheet.noSheets') }}</p>
      <div v-for="([k, list], i) in groups" :key="k">
        <button type="button" @click="toggleGroup(k, i)" :aria-expanded="isOpen(k, i)"
          class="w-full flex items-center gap-1 px-1 py-0.5 text-[10px] text-gray-400 hover:text-gray-200">
          <span>{{ isOpen(k, i) ? '▾' : '▸' }}</span>
          <span class="truncate">{{ k }}</span>
          <span class="ml-auto text-gray-600">{{ list.length }}</span>
        </button>
        <div v-if="isOpen(k, i)" class="flex flex-col gap-1">
          <div v-for="s in rowsOf(k, list)" :key="s.id" class="flex items-center gap-1.5 p-1 rounded-lg border"
            :class="currentId === s.id ? 'border-amber-500/60 bg-amber-950/40' : 'border-transparent hover:bg-gray-900'">
            <input type="checkbox" class="shrink-0" :checked="selected.includes(s.id)" @change="toggle(s.id)"
              :aria-label="t('loraSheet.select', { name: s.name })" />
            <button type="button" class="flex items-center gap-2 min-w-0 flex-1 text-left" @click="emit('open', s.id)">
              <img v-if="s.cover" :src="`/api/thumbnails/${s.cover}.webp`" class="w-10 h-10 rounded-lg object-cover shrink-0" loading="lazy" />
              <span v-else class="w-10 h-10 rounded-lg bg-gray-800 shrink-0" />
              <span class="min-w-0">
                <span class="block text-xs truncate" :title="s.name">{{ s.name }}</span>
                <span class="block text-[10px] text-gray-500 truncate">{{ s.unet }} · seed …{{ seedTail(s) }}</span>
                <span class="block text-[10px] text-gray-500">
                  {{ s.rows }}×{{ s.columns }} · {{ s.done }}/{{ s.pictures }}
                  <span v-if="s.drawing" class="text-amber-300 motion-safe:animate-pulse">●</span>
                  <span v-if="s.errors" class="text-red-400">⚠{{ s.errors }}</span>
                </span>
              </span>
            </button>
          </div>
          <button v-if="list.length > rowsOf(k, list).length" type="button"
            class="self-start px-1 text-[10px] text-gray-400 hover:text-gray-200" @click="showMore(k)">
            {{ t('loraSheet.listFilter.more', { n: list.length - rowsOf(k, list).length }) }}</button>
        </div>
      </div>
    </div>
  </aside>
</template>
