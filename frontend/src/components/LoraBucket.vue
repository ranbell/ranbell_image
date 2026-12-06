<script setup>
/**
 * LoRA buckets: gather pictures, let the VLM caption them, hand the set over.
 *
 * ranbell's part ends at the export folder — training happens outside
 * (e.g. docker-musubi reads the folder). Nothing here starts a training run.
 */
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import LoraDiagnosis from './LoraDiagnosis.vue'

const props = defineProps({
  show: { type: Boolean, default: false },
  // The gallery selection the screen was opened with; offered for adding.
  incomingShas: { type: Array, default: () => [] },
})
const emit = defineEmits(['close', 'toast', 'added', 'compare'])
const { t } = useI18n()

const buckets = ref([])
const current = ref(null)        // full bucket (with items)
const loading = ref(false)
const busy = ref(false)
const newName = ref('')
const targetDraft = ref('')
const settings = ref({ name: '', trigger: '', targets: [] })
const drafts = ref({})           // sha → caption being edited
const openFull = ref(new Set())  // sha whose full description is unfolded
const confirmDelete = ref(false)
const confirmRedescribe = ref(false)  // 'describe all' asks twice: hand edits go
const targetModels = ref([])     // [{id, label, caption_style}] the trainer side supports
const newTarget = ref('')
// Exports run per bucket: one bucket's export does not lock the others.
const exportingIds = ref(new Set())
const exporting = computed(() => !!current.value && exportingIds.value.has(current.value.id))
function setExporting(id, on) {
  const s = new Set(exportingIds.value)
  on ? s.add(id) : s.delete(id)
  exportingIds.value = s
}
// The bucket picked last, and a counter bumped by every change sent: a
// response for another bucket, or a poll that started before a change and
// lands after it, is not shown (it would jump back or undo the change).
const wantedId = ref('')
let writeSeq = 0
let pollTimer = null
const exportTimers = new Map()
// Pre-training diagnosis: bumped after a change that alters its reading, and
// the number of burn-in risks it last found (null = not read yet).
const diagVersion = ref(0)
const diagRisks = ref(null)
// Burn-in risks by picture (sha → tags its caption leaves out) and by tag,
// from the diagnosis; and the tag the list is narrowed to. The filter keeps
// the pictures it started with, so a caption fixed in it loses its mark in
// place and the rest still stand out.
const burnBySha = ref({})
const burnByTag = ref({})
const burnFilter = ref(null)  // { tag, shas: Set }
const shownItems = computed(() => {
  const items = current.value?.items || []
  const f = burnFilter.value
  return f ? items.filter(i => f.shas.has(i.sha256)) : items
})
function onBurnmap(m) {
  burnBySha.value = m?.bySha || {}
  burnByTag.value = m?.byTag || {}
}
function filterBurn({ tag, shas }) {
  burnFilter.value = { tag, shas: new Set(shas || burnByTag.value[tag] || []) }
}
watch(() => current.value?.id, () => { burnFilter.value = null })

const incoming = computed(() => props.incomingShas.filter(Boolean))
const incomingNew = computed(() => {
  const have = new Set((current.value?.items || []).map(i => i.sha256))
  return incoming.value.filter(s => !have.has(s))
})
const settingsDirty = computed(() => {
  const b = current.value
  if (!b) return false
  return settings.value.name !== b.name || settings.value.trigger !== b.trigger
    || settings.value.target_model !== b.target_model
    || JSON.stringify(settings.value.targets) !== JSON.stringify(b.targets)
})
const counts = computed(() => {
  const items = current.value?.items || []
  const c = { done: 0, pending: 0, error: 0, edited: 0, stale: 0 }
  for (const it of items) {
    if (it.status === 'done') c.done++
    else if (it.status === 'error') c.error++
    else c.pending++
    if (it.edited) c.edited++
    if (it.stale) c.stale++
  }
  return c
})
const stalled = computed(() => current.value && counts.value.pending > 0 && !current.value.captioning)
const canExport = computed(() => current.value && !(current.value.blockers || []).length && !settingsDirty.value)

async function api(path, opts = {}) {
  const resp = await fetch(path, {
    headers: opts.body ? { 'Content-Type': 'application/json' } : undefined,
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  })
  if (!resp.ok) {
    let detail = ''
    try { detail = (await resp.json()).detail } catch {}
    const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail || resp.status))
    err.detail = detail
    throw err
  }
  return resp.json()
}

function toast(msg, type = 'info') { emit('toast', { msg, type }) }

async function loadTargets() {
  const data = await api('/api/lora/targets')
  targetModels.value = data.targets || []
  if (!newTarget.value) newTarget.value = data.default || targetModels.value[0]?.id || ''
}

function targetLabel(id) {
  return targetModels.value.find(x => x.id === id)?.label || id
}

async function loadList() {
  const data = await api('/api/lora/buckets')
  buckets.value = data.buckets || []
}

function adopt(bucket) {
  if (!bucket || (wantedId.value && bucket.id !== wantedId.value)) return false
  current.value = bucket
  settings.value = {
    name: bucket.name, trigger: bucket.trigger, targets: [...bucket.targets],
    target_model: bucket.target_model,
  }
  // Keep a caption that is being typed; drop drafts the server already has.
  const next = {}
  for (const it of bucket.items) {
    const d = drafts.value[it.sha256]
    if (d !== undefined && d !== it.caption) next[it.sha256] = d
  }
  drafts.value = next
  schedulePoll()
  return true
}

async function openBucket(id) {
  wantedId.value = id
  loading.value = true
  confirmDelete.value = false
  confirmRedescribe.value = false
  try { adopt(await api(`/api/lora/buckets/${id}`)) }
  catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}

async function refresh() {
  if (!current.value) return
  const id = current.value.id
  const seq = writeSeq
  try {
    const b = await api(`/api/lora/buckets/${id}`)
    if (seq !== writeSeq || id !== wantedId.value) { schedulePoll(); return }
    // Settings being edited stay as typed (this bucket's own, never another's).
    const keep = settingsDirty.value && current.value?.id === id ? { ...settings.value } : null
    if (adopt(b) && keep) settings.value = keep
  } catch {}
  loadList().catch(() => {})
}

function schedulePoll() {
  clearTimeout(pollTimer)
  if (props.show && current.value && (current.value.captioning || counts.value.pending > 0)) {
    pollTimer = setTimeout(refresh, 3000)
  }
}

async function createBucket() {
  const name = newName.value.trim()
  if (!name) return
  busy.value = true
  try {
    const b = await api('/api/lora/buckets', {
      method: 'POST', body: { name, sha256s: incoming.value, target_model: newTarget.value || undefined },
    })
    newName.value = ''
    if (incoming.value.length) emit('added', incoming.value.length)
    wantedId.value = b.id
    adopt(b)
    await loadList()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}

async function addIncoming() {
  if (!current.value || !incomingNew.value.length) return
  busy.value = true
  writeSeq++
  try {
    const b = await api(`/api/lora/buckets/${current.value.id}/images`, {
      method: 'POST', body: { sha256s: incomingNew.value },
    })
    toast(t('lora.addedN', { n: b.added }), 'success')
    emit('added', b.added)
    adopt(b)
    diagVersion.value++
    loadList().catch(() => {})
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}

function addTarget() {
  const parts = targetDraft.value.split(/[,、\n]/).map(s => s.trim()).filter(Boolean)
  for (const p of parts) {
    if (!settings.value.targets.some(x => x.toLowerCase() === p.toLowerCase())) settings.value.targets.push(p)
  }
  targetDraft.value = ''
}
function removeTarget(i) { settings.value.targets.splice(i, 1) }

async function saveSettings() {
  if (targetDraft.value.trim()) addTarget()
  busy.value = true
  writeSeq++
  try {
    adopt(await api(`/api/lora/buckets/${current.value.id}`, {
      method: 'PATCH', body: { ...settings.value },
    }))
    loadList().catch(() => {})
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}

function captionValue(it) {
  return drafts.value[it.sha256] ?? it.caption
}
function onCaptionInput(it, value) {
  drafts.value = { ...drafts.value, [it.sha256]: value }
}
async function saveCaption(it) {
  const value = drafts.value[it.sha256]
  if (value === undefined || value === it.caption) return
  writeSeq++
  try {
    adopt(await api(`/api/lora/buckets/${current.value.id}/images/${it.sha256}/caption`, {
      method: 'PUT', body: { caption: value },
    }))
    diagVersion.value++
  } catch (e) { toast(e.message, 'error') }
}

async function recaption({ shas = [], step = 'strip', force = false } = {}) {
  busy.value = true
  writeSeq++
  try {
    const b = await api(`/api/lora/buckets/${current.value.id}/recaption`, {
      method: 'POST', body: { sha256s: shas, step, force },
    })
    adopt(b)
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}

// Every picture looked at again by the VLM — after the describe prompt
// changed, say. Hand edits are replaced, so the first press only asks.
async function redescribeAll() {
  if (!confirmRedescribe.value) { confirmRedescribe.value = true; return }
  confirmRedescribe.value = false
  await recaption({ shas: [], step: 'describe', force: true })
}

// Stop the caption job; waiting pictures stay waiting ("resume" goes on).
async function stopCaptions() {
  busy.value = true
  writeSeq++
  try {
    adopt(await api(`/api/lora/buckets/${current.value.id}/stop`, { method: 'POST' }))
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}

// "Resume": only the pictures that were waiting when the job stopped.
async function resume() {
  busy.value = true
  writeSeq++
  try {
    adopt(await api(`/api/lora/buckets/${current.value.id}/resume`, { method: 'POST' }))
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}

async function removeItem(it) {
  writeSeq++
  try {
    adopt(await api(`/api/lora/buckets/${current.value.id}/images/${it.sha256}`, { method: 'DELETE' }))
    diagVersion.value++
    loadList().catch(() => {})
  } catch (e) { toast(e.message, 'error') }
}

// "Learn this on purpose": a burn-in tag the trigger is meant to absorb.
async function setAbsorbOk(tags) {
  writeSeq++
  try {
    adopt(await api(`/api/lora/buckets/${current.value.id}`, { method: 'PATCH', body: { absorb_ok: tags } }))
  } catch (e) { toast(e.message, 'error') }
}

// From a diagnosis example to that picture's caption, ready to type.
function focusItem(sha) {
  const el = document.getElementById(`lora-item-${sha}`)
  if (!el) return
  // From the diagnosis: show the full text with what was taken out marked.
  if (!openFull.value.has(sha)) toggleFull(sha)
  el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  el.querySelector('textarea')?.focus({ preventScroll: true })
}

async function exportFolder() {
  busy.value = true
  try {
    const r = await api(`/api/lora/buckets/${current.value.id}/export`, { method: 'POST' })
    toast(t('lora.exportQueued', { path: r.path }), 'info')
    watchExport(r.job_id, r.path, current.value.id)
  } catch (e) {
    const d = e.detail
    toast(d?.error === 'no_export_dir' ? t('lora.noExportDir', { path: d.path })
      : d?.error === 'not_ready' ? t('lora.notReady', { why: (d.blockers || []).map(b => t(`lora.blocker.${b}`)).join(' / ') })
      : e.message, 'error')
  } finally { busy.value = false }
}

// The export runs as a job; follow it until it ends and say how it went.
// Keeps watching after the screen is closed, so the toast still arrives.
function watchExport(jobId, path, bucketId) {
  clearTimeout(exportTimers.get(bucketId))
  setExporting(bucketId, true)
  const started = Date.now()
  const tick = async () => {
    try {
      const data = await api('/api/jobs')
      const job = (data.jobs || []).find(j => j.id === jobId)
      if (job && ['succeeded', 'failed', 'cancelled'].includes(job.state)) {
        setExporting(bucketId, false)
        exportTimers.delete(bucketId)
        if (job.state === 'succeeded') {
          toast(t('lora.exportDone', { path: job.result?.path || path, n: job.result?.count ?? '' }), 'success')
        } else if (job.state === 'failed') {
          toast(t('lora.exportFailed', { error: job.error || '' }), 'error')
        } else {
          toast(t('lora.exportCancelled'), 'info')
        }
        if (current.value?.id === bucketId) refresh()
        return
      }
    } catch {}
    if (Date.now() - started > 30 * 60 * 1000) { setExporting(bucketId, false); return }
    exportTimers.set(bucketId, setTimeout(tick, 1500))
  }
  exportTimers.set(bucketId, setTimeout(tick, 1000))
}

function zipUrl() {
  return current.value ? `/api/lora/buckets/${current.value.id}/export.zip` : ''
}

async function deleteBucket() {
  if (!confirmDelete.value) { confirmDelete.value = true; return }
  try {
    await api(`/api/lora/buckets/${current.value.id}`, { method: 'DELETE' })
    current.value = null
    wantedId.value = ''
    confirmDelete.value = false
    await loadList()
  } catch (e) { toast(e.message, 'error') }
}

// The full description cut into plain and removed pieces, for marking what
// the strip took out (`removed` is [start, end) pairs from the backend).
function fullPieces(it) {
  const text = it.full_caption || ''
  const out = []
  let at = 0
  for (const [a, b] of it.removed || []) {
    if (a > at) out.push({ text: text.slice(at, a), removed: false })
    out.push({ text: text.slice(a, b), removed: true })
    at = b
  }
  if (at < text.length) out.push({ text: text.slice(at), removed: false })
  return out
}

function toggleFull(sha) {
  const s = new Set(openFull.value)
  s.has(sha) ? s.delete(sha) : s.add(sha)
  openFull.value = s
}

function statusLabel(it) {
  if (it.status === 'done') return it.edited ? t('lora.status.edited') : t('lora.status.done')
  return t(`lora.status.${it.status}`)
}
function statusClass(it) {
  return {
    done: it.edited ? 'bg-sky-900/60 text-sky-200' : 'bg-emerald-900/60 text-emerald-200',
    error: 'bg-red-900/60 text-red-200',
  }[it.status] || 'bg-amber-900/60 text-amber-200 motion-safe:animate-pulse'
}

function fmtDate(v) {
  if (!v) return ''
  const d = typeof v === 'number' ? new Date(v * 1000) : new Date(v)
  return d.toLocaleString()
}

watch(() => props.show, async (open) => {
  if (!open) { clearTimeout(pollTimer); return }
  try {
    await Promise.all([loadList(), loadTargets()])
    // Opened with a selection and a single bucket → that one; else the latest.
    if (!current.value && buckets.value.length) await openBucket(buckets.value[0].id)
    else if (current.value) await refresh()
  } catch (e) { toast(e.message, 'error') }
}, { immediate: true })

// Escape closes this modal and does not reach the gallery behind it.
function onKey(e) {
  if (!props.show || e.key !== 'Escape') return
  e.stopPropagation()
  e.preventDefault()
  emit('close')
}
watch(() => props.show, open => {
  if (open) document.addEventListener('keydown', onKey, true)
  else document.removeEventListener('keydown', onKey, true)
}, { immediate: true })

// Hovering a cropped tile shows the whole thumbnail (uncropped) beside it.
// Fixed-positioned so the scrolling picture list does not clip it.
const PEEK = 300   // settings.thumbnail_size: the thumbnail's long side
const peek = ref(null)  // { sha, left, top }
function showPeek(sha, e) {
  const r = e.currentTarget.getBoundingClientRect()
  const gap = 8
  let left = r.right + gap
  if (left + PEEK > window.innerWidth - gap) left = Math.max(gap, r.left - gap - PEEK)
  const top = Math.min(Math.max(gap, r.top + r.height / 2 - PEEK / 2), window.innerHeight - gap - PEEK)
  peek.value = { sha, left, top }
}
function hidePeek() { peek.value = null }
watch(() => props.show, open => { if (!open) hidePeek() })

onBeforeUnmount(() => {
  clearTimeout(pollTimer)
  for (const timer of exportTimers.values()) clearTimeout(timer)
  document.removeEventListener('keydown', onKey, true)
})
</script>

<template>
  <div v-if="show"
    class="fixed inset-0 z-[var(--z-modal,9999)] flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
    @click.self="emit('close')">
    <div role="dialog" aria-modal="true" aria-labelledby="lora-title"
      class="relative w-full max-w-6xl h-[90vh] flex flex-col md:flex-row rounded-2xl overflow-hidden
             bg-slate-950/95 border border-amber-500/30 shadow-2xl text-gray-200">
      <button type="button" :aria-label="t('lora.close')" @click="emit('close')"
        class="absolute top-3 right-3 z-10 w-8 h-8 rounded-full bg-gray-800 hover:bg-gray-700 text-gray-300">✕</button>
      <div v-if="peek" class="fixed z-20 pointer-events-none flex items-center justify-center rounded-lg
             bg-gray-950 border border-gray-700 shadow-2xl"
        :style="{ left: `${peek.left}px`, top: `${peek.top}px`, width: `${PEEK}px`, height: `${PEEK}px` }">
        <img :src="`/api/thumbnails/${peek.sha}.webp`" class="max-w-full max-h-full object-contain rounded-lg" />
      </div>

      <!-- Bucket list -->
      <aside class="w-full md:w-64 shrink-0 border-b md:border-b-0 md:border-r border-gray-800 p-4 flex flex-col gap-3">
        <h3 id="lora-title" class="font-bold text-amber-200">{{ t('lora.title') }}</h3>
        <p class="text-[11px] text-gray-500 leading-snug">{{ t('lora.subtitle') }}</p>

        <label v-if="targetModels.length" class="flex items-center gap-2 text-[11px] text-gray-400">
          {{ t('lora.targetModel') }}
          <select v-model="newTarget" class="flex-1 px-2 py-1 rounded-lg bg-gray-900 border border-gray-700 text-xs text-gray-200">
            <option v-for="m in targetModels" :key="m.id" :value="m.id">{{ m.label }}</option>
          </select>
        </label>
        <form class="flex gap-1" @submit.prevent="createBucket">
          <input v-model="newName" :placeholder="t('lora.newBucket')"
            class="flex-1 min-w-0 px-2 py-1.5 rounded-lg bg-gray-900 border border-gray-700 text-sm" />
          <button type="submit" :disabled="busy || !newName.trim()"
            class="px-2 py-1.5 rounded-lg bg-amber-700/70 hover:bg-amber-600 text-xs disabled:opacity-40">
            {{ incoming.length ? t('lora.createWith', { n: incoming.length }) : t('lora.create') }}
          </button>
        </form>

        <div class="flex-1 overflow-y-auto flex flex-col gap-1.5 min-h-0">
          <button v-for="b in buckets" :key="b.id" type="button" @click="openBucket(b.id)"
            class="flex items-center gap-2 p-2 rounded-xl text-left border transition-colors"
            :class="current?.id === b.id ? 'bg-amber-900/30 border-amber-500/50' : 'bg-gray-900/50 border-gray-800 hover:bg-gray-800/70'">
            <img v-if="b.cover" :src="`/api/thumbnails/${b.cover}.webp`" class="w-9 h-9 rounded-lg object-cover" loading="lazy" />
            <div v-else class="w-9 h-9 rounded-lg bg-gray-800" />
            <div class="min-w-0">
              <div class="text-sm truncate">{{ b.name }}
                <span class="ml-1 text-[10px] px-1.5 rounded bg-gray-800 text-gray-400">{{ targetLabel(b.target_model) }}</span>
              </div>
              <div class="text-[10px] text-gray-500">
                {{ t('lora.countLine', { n: b.count }) }}
                <span v-if="b.pending" class="text-amber-300"> · {{ t('lora.pendingN', { n: b.pending }) }}</span>
                <span v-if="b.errors" class="text-red-300"> · {{ t('lora.errorsN', { n: b.errors }) }}</span>
              </div>
            </div>
          </button>
          <p v-if="!buckets.length" class="text-xs text-gray-500 py-6 text-center">{{ t('lora.empty') }}</p>
        </div>
      </aside>

      <!-- Bucket detail -->
      <section class="flex-1 min-w-0 flex flex-col">
        <div v-if="!current" class="flex-1 flex items-center justify-center text-sm text-gray-500">
          {{ loading ? t('lora.loading') : t('lora.pick') }}
        </div>

        <template v-else>
          <!-- Settings -->
          <div class="p-4 pr-14 border-b border-gray-800 flex flex-col gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <input v-model="settings.name" class="px-2 py-1 rounded-lg bg-gray-900 border border-gray-700 font-semibold" />
              <label class="text-xs text-gray-400">{{ t('lora.trigger') }}</label>
              <input v-model="settings.trigger" :placeholder="t('lora.triggerHint')"
                class="w-40 px-2 py-1 rounded-lg bg-gray-900 border border-gray-700 text-sm font-mono" />
              <label class="text-xs text-gray-400" :title="t('lora.targetModelHelp')">{{ t('lora.targetModel') }}</label>
              <select v-model="settings.target_model"
                class="px-2 py-1 rounded-lg bg-gray-900 border border-gray-700 text-sm">
                <option v-for="m in targetModels" :key="m.id" :value="m.id">{{ m.label }}</option>
                <option v-if="!targetModels.some(m => m.id === settings.target_model)" :value="settings.target_model">
                  {{ settings.target_model }}
                </option>
              </select>
              <span class="text-[11px] text-gray-500">{{ t('lora.folder') }}: {{ current.slug }}</span>
            </div>
            <p v-if="!settings.trigger.trim() && settings.targets.length"
              class="text-[11px] text-amber-300">⚠ {{ t('lora.noTriggerWarning') }}</p>
            <div class="flex flex-wrap items-center gap-1.5">
              <label class="text-xs text-gray-400" :title="t('lora.targetsHelp')">{{ t('lora.targets') }}</label>
              <span v-for="(tg, i) in settings.targets" :key="tg"
                class="flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-900/50 border border-amber-600/40 text-xs">
                {{ tg }}
                <button type="button" class="text-amber-300 hover:text-white" @click="removeTarget(i)">✕</button>
              </span>
              <input v-model="targetDraft" :placeholder="t('lora.targetsHint')"
                class="w-56 px-2 py-0.5 rounded-lg bg-gray-900 border border-gray-700 text-xs"
                @keydown.enter.prevent="addTarget" />
              <button v-if="settingsDirty || targetDraft.trim()" type="button" :disabled="busy" @click="saveSettings"
                class="ml-auto px-3 py-1 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs text-black font-semibold disabled:opacity-40">
                {{ t('lora.saveSettings') }}
              </button>
            </div>
            <p class="text-[11px] text-gray-500">{{ t('lora.targetsHelp') }}</p>
            <p v-if="settings.target_model !== current.target_model" class="text-[11px] text-amber-300">
              {{ t('lora.targetModelChange') }}
            </p>
          </div>

          <!-- Status and actions -->
          <div class="px-4 py-2 border-b border-gray-800 flex flex-wrap items-center gap-2 text-xs">
            <span class="text-gray-300">{{ t('lora.countLine', { n: current.items.length }) }}</span>
            <span class="text-emerald-300">{{ t('lora.doneN', { n: counts.done }) }}</span>
            <span v-if="counts.pending" class="text-amber-300">
              {{ current.captioning ? t('lora.captioningN', { n: counts.pending }) : t('lora.pendingN', { n: counts.pending }) }}
            </span>
            <span v-if="counts.error" class="text-red-300">{{ t('lora.errorsN', { n: counts.error }) }}</span>
            <span v-if="counts.stale" class="text-sky-300">{{ t('lora.staleN', { n: counts.stale }) }}</span>

            <button v-if="current.captioning" type="button" :disabled="busy" @click="stopCaptions"
              :title="t('lora.stopHelp')"
              class="px-2 py-1 rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-300 disabled:opacity-40">⏹ {{ t('lora.stop') }}</button>
            <button v-if="stalled" type="button" @click="resume"
              class="px-2 py-1 rounded-lg bg-amber-800/60 hover:bg-amber-700">{{ t('lora.resume') }}</button>
            <button v-if="counts.error" type="button" @click="recaption({ shas: current.items.filter(i => i.status === 'error').map(i => i.sha256), step: 'describe' })"
              class="px-2 py-1 rounded-lg bg-red-900/60 hover:bg-red-800">{{ t('lora.retryErrors') }}</button>
            <button v-if="counts.stale" type="button" @click="recaption({ shas: current.items.filter(i => i.stale).map(i => i.sha256), step: 'strip', force: true })"
              class="px-2 py-1 rounded-lg bg-sky-900/60 hover:bg-sky-800">{{ t('lora.overwriteStale') }}</button>
            <button v-if="current.items.length && !counts.pending" type="button" :disabled="busy" @click="redescribeAll"
              :title="t('lora.redescribeAllHelp')"
              class="px-2 py-1 rounded-lg disabled:opacity-40"
              :class="confirmRedescribe ? 'bg-amber-700 text-white' : 'bg-gray-800 text-gray-400 hover:text-gray-200'">
              {{ confirmRedescribe ? t('lora.redescribeAllConfirm', { n: current.items.length }) : t('lora.redescribeAll') }}
            </button>
            <button v-if="confirmRedescribe" type="button" class="text-gray-500 hover:text-gray-300"
              @click="confirmRedescribe = false">{{ t('lora.cancel') }}</button>

            <div class="ml-auto flex items-center gap-2">
              <button v-if="incomingNew.length" type="button" :disabled="busy" @click="addIncoming"
                class="px-3 py-1 rounded-lg bg-purple-800/70 hover:bg-purple-700 disabled:opacity-40">
                {{ t('lora.addSelected', { n: incomingNew.length }) }}
              </button>
              <span v-if="diagRisks" class="px-2 py-0.5 rounded-full bg-red-900/50 text-red-200 text-[11px]"
                :title="t('lora.diag.badgeHelp')">{{ t('lora.diag.risksN', { n: diagRisks }) }}</span>
              <button type="button" :disabled="busy || exporting || !canExport" @click="exportFolder"
                :title="(current.blockers || []).map(b => t(`lora.blocker.${b}`)).join(' / ')"
                class="px-3 py-1 rounded-lg bg-emerald-700 hover:bg-emerald-600 font-semibold disabled:opacity-40">
                {{ exporting ? t('lora.exporting') : t('lora.export') }}
              </button>
              <a v-if="canExport" :href="zipUrl()" class="px-3 py-1 rounded-lg bg-gray-800 hover:bg-gray-700">{{ t('lora.zip') }}</a>
              <button type="button" class="px-3 py-1 rounded-lg bg-gray-800 hover:bg-gray-700"
                @click="emit('compare', { bucket_id: current.id, slug: current.slug, trigger: current.trigger })">
                {{ t('lora.compareSheet') }}
              </button>
              <button type="button" @click="deleteBucket"
                class="px-2 py-1 rounded-lg" :class="confirmDelete ? 'bg-red-700 text-white' : 'bg-gray-800 text-gray-400 hover:text-red-300'">
                {{ confirmDelete ? t('lora.deleteConfirm') : t('lora.delete') }}
              </button>
            </div>
          </div>
          <div v-if="current.exported_at" class="px-4 py-1 text-[11px] text-gray-500 border-b border-gray-800">
            {{ t('lora.lastExport', { when: fmtDate(current.exported_at), path: current.export_path }) }}
          </div>

          <LoraDiagnosis :bucket-id="current.id" :absorb-ok="current.absorb_ok || []" :version="diagVersion"
            @absorb="setAbsorbOk" @remove="sha => removeItem({ sha256: sha })" @focus="focusItem"
            @risks="n => diagRisks = n" @burnmap="onBurnmap" @filter="filterBurn" />
          <div v-if="burnFilter" class="px-4 py-1.5 flex items-center gap-2 text-xs border-b border-gray-800 bg-red-950/30">
            <span class="text-red-200">{{ t('lora.diag.filtering', { tag: burnFilter.tag, n: burnFilter.shas.size }) }}</span>
            <span class="text-[11px] text-gray-400">{{ t('lora.diag.filterLeft', { n: shownItems.filter(i => (burnBySha[i.sha256] || []).includes(burnFilter.tag)).length }) }}</span>
            <button type="button" class="ml-auto px-2 py-0.5 rounded bg-gray-800 hover:bg-gray-700" @click="burnFilter = null">
              {{ t('lora.diag.filterClear') }}
            </button>
          </div>

          <!-- Pictures -->
          <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-3 min-h-0">
            <p v-if="!current.items.length" class="text-sm text-gray-500 text-center py-10">{{ t('lora.noItems') }}</p>
            <div v-for="it in shownItems" :key="it.sha256" :id="`lora-item-${it.sha256}`" class="flex gap-3 p-2 rounded-xl bg-gray-900/60 border border-gray-800">
              <img :src="`/api/thumbnails/${it.sha256}.webp`" class="w-28 h-28 rounded-lg object-cover shrink-0" loading="lazy"
                @mouseenter="showPeek(it.sha256, $event)" @mouseleave="hidePeek" />
              <div class="flex-1 min-w-0 flex flex-col gap-1">
                <div class="flex items-center gap-2 text-[11px]">
                  <span class="px-2 py-0.5 rounded-full" :class="statusClass(it)">{{ statusLabel(it) }}</span>
                  <span v-if="it.stale" class="text-sky-300">{{ t('lora.staleOne') }}</span>
                  <button v-for="tag in burnBySha[it.sha256] || []" :key="tag" type="button"
                    class="px-1.5 rounded-full bg-red-900/50 text-red-200 hover:bg-red-800/60 font-mono"
                    :title="t('lora.diag.unsaidHere', { tag })" @click="filterBurn({ tag })">🔥 {{ tag }}</button>
                  <span v-if="it.error" class="text-red-300 truncate" :title="it.error">{{ it.error }}</span>
                  <div class="ml-auto flex gap-1">
                    <button v-if="it.full_caption" type="button" class="text-gray-400 hover:text-gray-200" @click="toggleFull(it.sha256)">
                      {{ openFull.has(it.sha256) ? t('lora.hideFull') : t('lora.showFull') }}
                    </button>
                    <button type="button" class="text-gray-400 hover:text-amber-200"
                      @click="recaption({ shas: [it.sha256], step: 'describe', force: true })">{{ t('lora.redescribe') }}</button>
                    <button type="button" class="text-gray-500 hover:text-red-300" @click="removeItem(it)">{{ t('lora.remove') }}</button>
                  </div>
                </div>
                <textarea :value="captionValue(it)" rows="3" :placeholder="t('lora.captionPlaceholder')"
                  :disabled="it.status !== 'done' && it.status !== 'error'"
                  class="w-full px-2 py-1 rounded-lg bg-gray-950 border border-gray-700 text-xs leading-relaxed resize-y disabled:opacity-50"
                  @input="onCaptionInput(it, $event.target.value)" @blur="saveCaption(it)" />
                <div v-if="openFull.has(it.sha256)" class="flex flex-col gap-0.5 border-l-2 border-gray-700 pl-2">
                  <p class="text-[11px] text-gray-400 whitespace-pre-wrap"><template v-for="(piece, i) in fullPieces(it)" :key="i"><mark v-if="piece.removed"
                    class="bg-amber-900/60 text-amber-100 rounded px-0.5">{{ piece.text }}</mark><template v-else>{{ piece.text }}</template></template></p>
                  <span v-if="it.removed?.length" class="text-[10px] text-gray-500">{{ t('lora.removedLegend') }}</span>
                </div>
              </div>
            </div>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>
