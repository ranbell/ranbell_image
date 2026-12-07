<script setup>
import { ref, computed, watch, onMounted, onUnmounted, nextTick, defineAsyncComponent } from 'vue'
import { useI18n } from 'vue-i18n'
import { jobLabel, jobProgress } from './jobLabel.js'
import { saveAndSyncToken } from './apiToken.js'
import { forceSimulation, forceLink, forceManyBody, forceCenter, forceCollide } from 'd3-force'
import SceneSheetEditor from './components/refine/SceneSheetEditor.vue'
import RefineSteps from './components/refine/RefineSteps.vue'
import ProgressBar from './components/ProgressBar.vue'
import { useControlRoom } from './composables/useControlRoom.js'
import { useInspireSession } from './composables/useInspireSession.js'
import { useInvokeSession } from './composables/useInvokeSession.js'
// **The screens load when first opened**, not with the gallery. Each was in the
// first download whether or not it was ever used (one 1.1 MB file).
// A tab left open across a redeploy asks for file names the server no longer
// has; `vite:preloadError` below reloads the page once instead of a dead button.
const lazy = (load) => defineAsyncComponent({
  loader: load,
  onError: (err, retry, fail, attempts) => (attempts <= 2 ? retry() : fail(err)),
})
const AnalyzerModal = lazy(() => import('./components/AnalyzerModal.vue'))
const AdminModal = lazy(() => import('./components/AdminModal.vue'))
const LoraBucket = lazy(() => import('./components/LoraBucket.vue'))
const LoraSheet = lazy(() => import('./components/LoraSheet.vue'))
const LoraCompareBoard = lazy(() => import('./components/LoraCompareBoard.vue'))
const InspirePanel = lazy(() => import('./components/InspirePanel.vue'))
const InvokePanel = lazy(() => import('./components/InvokePanel.vue'))
const MusePanel = lazy(() => import('./components/MusePanel.vue'))
const VideoStudio = lazy(() => import('./components/VideoStudio.vue'))
const CharacterGallery = lazy(() => import('./components/CharacterGallery.vue'))
const ActressDiaryModal = lazy(() => import('./components/muse/ActressDiaryModal.vue'))
const CharacterDossier = lazy(() => import('./components/muse/CharacterDossier.vue'))
const ControlRoom = lazy(() => import('./components/ControlRoom.vue'))

const { fetchDaily: fetchDailyOracle } = useInvokeSession()

const { t, te, locale } = useI18n()
function toggleLocale() {
  locale.value = locale.value === 'ja' ? 'en' : 'ja'
  localStorage.setItem('locale', locale.value)
}

// ── Toast ────────────────────────────────────────────────────────────────────
const toast = ref(null)  // { msg, type: 'info'|'success'|'error' }
let _toastTimer = null
function showToast(msg, type = 'info', duration = 3500) {
  clearTimeout(_toastTimer)
  toast.value = { msg, type }
  _toastTimer = setTimeout(() => { toast.value = null }, duration)
}

// ── Core state ────────────────────────────────────────────────────────────────
const images = ref([])
const total = ref(0)
const nextCursor = ref(null)
const LIMIT = 100
const loading = ref(false)
const hasMore = ref(true)
const pendingGalleryRefresh = ref(false)

// ── Backend readiness ─────────────────────────────────────────────────────────
const backendStatus = ref('connecting') // 'connecting' | 'starting' | 'ready'
const backendActivity = ref(null)       // { job, scan } from /health when running
const dismissedWarnings = ref(false)

// **Say what the database is still doing.** Payload indexes are asked for with
// `wait=False`, so the app is usable while Qdrant builds them. `/api/health`
// carries the count only while some are missing, so a settled instance reports
// nothing and this stops polling on its own.
const indexProgress = ref(null)
let _indexTimer = null

async function pollIndexProgress() {
  clearTimeout(_indexTimer)
  try {
    const r = await fetch('/api/health')
    const data = r.ok ? await r.json() : null
    indexProgress.value = data?.indexes || null
  } catch {
    indexProgress.value = null
  }
  const p = indexProgress.value
  if (p && p.ready < p.total) _indexTimer = setTimeout(pollIndexProgress, 10000)
}

function warningText(w) {
  if (typeof w === 'string') return w
  const key = w?.key ? `startupWarning.${w.key}` : ''
  if (key && te(key)) return t(key, w.params || {})
  return w?.text || ''
}

async function waitForBackend() {
  while (true) {
    try {
      const r = await fetch('/api/health')
      if (r.ok) {
        const data = await r.json()
        backendActivity.value = data
        indexProgress.value = data.indexes || null
        if (data.ready) {
          backendStatus.value = 'ready'
          if (indexProgress.value) pollIndexProgress()
          return
        }
        backendStatus.value = 'starting'
      } else {
        backendStatus.value = 'connecting'
      }
    } catch {
      backendStatus.value = 'connecting'
    }
    await new Promise(res => setTimeout(res, 1500))
  }
}

// ── Job stream ────────────────────────────────────────────────────────────────
const jobsMap = ref(new Map())   // job.id -> job dict
// A getter so the job list is handed over without being rebuilt every time (the
// studio picks up the progress).
function getJobsMap() { return jobsMap.value }
let _jobEventSource = null

// Terminal jobs accumulate for the whole session via SSE upserts, while the
// backend keeps only 100 finished jobs (spooler _HISTORY_MAXLEN) — so anything
// beyond this cap could never survive a reload anyway. Active jobs are never
// pruned. Keeps the ~19 computeds that scan the whole map O(bounded).
const TERMINAL_JOB_STATES = new Set(['succeeded', 'failed', 'cancelled'])
const MAX_TERMINAL_JOBS = 200
function pruneJobsMap(map) {
  let terminal = 0
  for (const j of map.values()) if (TERMINAL_JOB_STATES.has(j.state)) terminal++
  if (terminal <= MAX_TERMINAL_JOBS) return map
  const doomed = [...map.values()]
    .filter(j => TERMINAL_JOB_STATES.has(j.state))
    .sort((a, b) => (b.created_at ?? 0) - (a.created_at ?? 0))
    .slice(MAX_TERMINAL_JOBS)
  for (const j of doomed) map.delete(j.id)
  return map
}

// ── Control Room ──────────────────────────────────────────────────────────────
const controlRoomVisible = ref(false)
const resourcesRef = ref([])
const disksRef = ref([])
const diskCautionPct = ref(75)
const diskFaultPct = ref(90)
const jobStreamConnected = ref(false)
const cr = useControlRoom(jobsMap, resourcesRef)
const { masterStatus, ingestEvent: crIngestEvent } = cr

// ── Remote resource connection status ─────────────────────────────────────────
function _resourceStatus(name) {
  const res = resourcesRef.value.find(r => r.name === name)
  if (!res) return 'unknown'   // SSE まだ未受信 → 警告を出さない
  if (res.reachable) return 'ok'
  return res.last_ok == null ? 'starting' : 'fault'
}
const comfyOffline = computed(() => {
  const s = _resourceStatus('remote-comfyui')
  return s === 'fault' || s === 'starting'
})
const ollamaOffline = computed(() => {
  const s = _resourceStatus('remote-ollama')
  return s === 'fault' || s === 'starting'
})

const hasAnyActiveJob = computed(() =>
  [...jobsMap.value.values()].some(j => j.state === 'running' || j.state === 'cancelling')
)

const SCAN_TITLES = new Set(['scan_heal', 'scan_sync', 'scan_strict', 'scan_full', 'meta_update'])
// Both stages: WD14 tagging (TAGGING lane) chains the embedding (EMBEDDING lane).
// Tagging was missing, so the AI tab could not stop it and did not refresh after it.
const PIPELINE_TITLES = new Set([
  'ai_tagging', 'ai_tagging_auto', 'ai_tagging_post_scan',
  'ai_pipeline', 'ai_pipeline_auto', 'ai_pipeline_post_scan', 'ai_pipeline_continue',
])

// SYNC lane scan jobs (running / cancelling / queued)
const scanState = computed(() =>
  [...jobsMap.value.values()].find(
    j => SCAN_TITLES.has(j.title) &&
         (j.state === 'running' || j.state === 'cancelling' || j.state === 'queued')
  ) || null
)

const selected = ref(null)
const wd14Copied = ref(false)
const showAiResetConfirm = ref(false)
const sentinel = ref(null)
const sentinelVisible = ref(false)
const mainEl = ref(null)

const info = ref(null)

// ── Search & filter ───────────────────────────────────────────────────────────
const searchQuery = ref('')
const sortOrder = ref(localStorage.getItem('sortOrder') || 'newest')
const tags = ref([])
const tagsFilter = ref({}) // { "tag": "include" } — selected tags pool
const tagSearch = ref('')
const tagsExpanded = ref(false)
const tagLogic = ref('and')         // 'and' | 'or'
const searchMode = ref('semantic')   // 'keyword' | 'semantic'
const activeModels = ref([])        // selected model names (OR logic)
const modelFilteredTagSet = ref(null) // Set<string> | null — tags in model-only filtered results
const starFilter = ref(null)        // null | 1..5 — ≥N stars filter
const videoFilter = ref(null)       // null | 'talk' | 'prompt' — made into a video in the studio
const categoryFilter = ref('all')   // 'all' | 'AI' | 'NR'
// Muse board sketches are registered in the library but hidden here by
// default — six 512px throwaways per run would otherwise bury everything.
const showDrafts = ref(false)
const alignMinFilter = ref(null)    // null | 0.6 | 0.7 | 0.8
const colorPickerVisible = ref(false)

// ── Date timeline slider ──────────────────────────────────────────────────────
const dateRangeMin = ref(null)      // ISO string — earliest image mtime
const dateRangeMax = ref(null)      // ISO string — latest image mtime
const dateRangeLoading = ref(false)
const dateRangeError = ref(false)
const sliderTimestamp = ref(null)   // number(ms) | null
let _dateSeekTimer = null

// ── Color Picker search ────────────────────────────────────────────────────────
const colorPickHex = ref('#ff6b6b')         // selected hex color
const colorPickDistance = ref(20)           // CIE76 ΔE distance threshold
const colorPickExcludeOpposite = ref(false) // exclude opposite hues
const colorPickLoading = ref(false)
const colorPickActive = ref(false)          // true when color pick results are displayed
const modelFacets = ref([])         // [{model, count}, ...] from /api/images/facets
// Which Muse is in the picture. Single-select: 「みおの写真」 ("a photo of Mio") is
// one girl, and
// a union of two casts is not a question anyone has asked for.
const characterFacets = ref([])     // [{character_id, name, shoot, board, count}]
const activeCharacter = ref(null)   // character_id | null

// ── Folder view ───────────────────────────────────────────────────────────────
const viewMode = ref(localStorage.getItem('viewMode') || 'flat')  // 'flat' | 'folder'
const activeDir = ref(null)    // null | string (path_rel)
const dirs = ref([])
const dirsLoading = ref(false)

const SORT_OPTIONS = computed(() => [
  { value: 'newest',      label: t('header.sort.newest') },
  { value: 'oldest',      label: t('header.sort.oldest') },
  { value: 'rating_desc', label: t('header.sort.ratingDesc') },
  { value: 'align_desc',  label: t('header.sort.alignDesc') },
  { value: 'name_asc',    label: t('header.sort.nameAsc') },
  { value: 'name_desc',   label: t('header.sort.nameDesc') },
  { value: 'size_desc',   label: t('header.sort.sizeDesc') },
  { value: 'size_asc',    label: t('header.sort.sizeAsc') },
])

function setSort(val) {
  sortOrder.value = val
  localStorage.setItem('sortOrder', val)
  if (!['newest', 'oldest'].includes(val)) sliderTimestamp.value = null
  fetchImages(true)
}

// ── Tag autocomplete ──────────────────────────────────────────────────────────
const tagSuggestions = ref([])
const showSuggestions = ref(false)
const suggestionIndex = ref(-1)
let suggestTimer = null

// ── AI state ──────────────────────────────────────────────────────────────────
const aiStatus = ref(null)

// The AI pipeline job in progress (either stage), a running one before a queued one
const pipelineState = computed(() => {
  const live = [...jobsMap.value.values()].filter(j => PIPELINE_TITLES.has(j.title))
  return live.find(j => j.state === 'running' || j.state === 'cancelling')
    || live.find(j => j.state === 'queued') || null
})

// All jobs (created_at is epoch seconds as float)
const allJobs = computed(() =>
  Array.from(jobsMap.value.values())
    .sort((a, b) => b.created_at - a.created_at)
)

// Active jobs other than scan / pipeline / generation
const otherActiveJobs = computed(() =>
  Array.from(jobsMap.value.values()).filter(j =>
    (j.state === 'running' || j.state === 'queued' || j.state === 'cancelling') &&
    !SCAN_TITLES.has(j.title) &&
    !PIPELINE_TITLES.has(j.title) &&
    j.lane !== 'gen'
  )
)

// Header job summary: first job + remaining count
const headerActiveJobs = computed(() => {
  const list = []
  if (scanState.value) list.push(scanState.value)
  // Either stage of the AI pipeline (tagging used to show here only as "other")
  if (pipelineState.value) list.push(pipelineState.value)
  if (refining.value || refinePhase.value === 'comfy')
    list.push({ id: '__refine__', title: 'refine', state: 'running', progress_text: '', progress: 0 })
  if (inspireRunning.value)
    list.push({ id: '__inspire__', title: 'inspire', state: 'running', progress_text: '', progress: 0 })
  list.push(...otherActiveJobs.value)
  return list
})
// ── Alignment ─────────────────────────────────────────────────────────────────
// Written in place. A ref'd Map is already deeply reactive, so `.set()` is
// tracked and the gallery re-renders only the cards whose key changed; replacing
// the Map instead changes its identity, which invalidates every card that reads
// it. With one copy per page fetch that is quadratic in scroll depth — the cost
// the old MAX_GALLERY_IMAGES cap was really holding back.
const alignmentCache = ref(new Map())        // sha256 -> record | null
const alignmentEvaluating = ref(new Map())  // sha256 -> job_id (while queued/running)

// ── Muse: diary link + character chips on photo detail ─────────────────────
const museDiaryCache = ref(new Map())        // `${characterId}:${sha256}` -> diary | null
const museDiaryModal = ref({ show: false, characterId: '', characterName: '', diaryId: '' })
const museDossierId = ref('')

function diaryCacheKey(characterId, sha256) {
  return `${characterId}:${sha256}`
}
async function loadMuseDiaryLink(sha256, characterId) {
  if (!characterId || !sha256) return
  const key = diaryCacheKey(characterId, sha256)
  if (museDiaryCache.value.has(key)) return
  try {
    const r = await fetch(`/api/characters/${characterId}/diaries/by-image/${sha256}`)
    const data = r.ok ? await r.json() : null
    museDiaryCache.value.set(key, data?.diary || null)
  } catch {
    museDiaryCache.value.set(key, null)
  }
}
function museDiaryFor(characterId, sha256) {
  if (!characterId || !sha256) return null
  return museDiaryCache.value.get(diaryCacheKey(characterId, sha256)) || null
}
function openMuseDiaryLink(img, characterId) {
  const cid = characterId || img.character_id
  const diary = museDiaryFor(cid, img.sha256)
  const name = cid === img.partner_character_id
    ? (img.partner_character_name || '')
    : (img.character_name || '')
  museDiaryModal.value = {
    show: true,
    characterId: cid,
    characterName: name,
    diaryId: diary?.id || '',
  }
}
function openPhotoCharacter(characterId) {
  if (characterId) museDossierId.value = characterId
}

// Batch-fetch alignment for currently displayed images and populate cache (fire-and-forget)
async function fetchAlignmentsForImages(imgs) {
  const uncached = imgs.map(i => i.sha256).filter(s => !alignmentCache.value.has(s))
  if (!uncached.length) return
  try {
    const r = await fetch('/api/alignment/batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sha256s: uncached }),
    })
    if (!r.ok) return
    const records = await r.json()  // { sha256: record }
    for (const sha256 of uncached) alignmentCache.value.set(sha256, records[sha256] ?? null)
  } catch {}
}

async function loadAlignment(sha256) {
  if (alignmentCache.value.has(sha256)) return
  try {
    const r = await fetch(`/api/alignment/${sha256}`)
    const record = r.ok ? await r.json() : null
    alignmentCache.value.set(sha256, record)
  } catch {
    alignmentCache.value.set(sha256, null)
  }
}

async function navigateToSource(sha256) {
  const found = images.value.find(i => i.sha256 === sha256)
  if (found) {
    selected.value = found
    return
  }
  try {
    const r = await fetch(`/api/images/${sha256}`)
    if (r.ok) selected.value = await r.json()
  } catch (e) {
    console.error('navigateToSource failed', e)
  }
}

async function triggerAlignmentEvaluate(sha256) {
  if (alignmentEvaluating.value.has(sha256)) return
  try {
    const r = await fetch(`/api/alignment/evaluate/single/${sha256}`, { method: 'POST' })
    if (r.ok) {
      const { job_id } = await r.json()
      // Record job_id so we can remove it when completion is detected via SSE
      alignmentEvaluating.value = new Map(alignmentEvaluating.value).set(sha256, job_id)
    }
  } catch (e) {
    console.error('Alignment evaluate failed', e)
  }
}

const selectedIds = ref(new Set())
const hoveredThumbnailSha = ref(null)
const hoveredThumbnailStyle = ref({})
const bucketHovered = ref(false)
const bucketBadgeRef = ref(null)
const bucketPopupStyle = ref({})

function onBucketMouseEnter() {
  bucketHovered.value = true
  if (bucketBadgeRef.value) {
    const rect = bucketBadgeRef.value.getBoundingClientRect()
    bucketPopupStyle.value = {
      bottom: (window.innerHeight - rect.top + 10) + 'px',
      left: rect.left + 'px'
    }
  }
}

function onThumbMouseEnter(event, sha) {
  hoveredThumbnailSha.value = sha
  const rect = event.currentTarget.getBoundingClientRect()
  hoveredThumbnailStyle.value = {
    bottom: (window.innerHeight - rect.top + 10) + 'px',
    left: (rect.left + rect.width / 2) + 'px',
    transform: 'translateX(-50%)'
  }
}
const showRefine = ref(false)
// Where Refine's LLM calls go (Admin → External LLM server). On an external
// server num_ctx is fixed when the model is loaded, so the picker is replaced
// by the server's own window; temperature is still sent.
const refineRoute = computed(() => aiStatus.value?.llm_routes?.refine || { backend: 'ollama' })
const refineExternal = computed(() => refineRoute.value.backend === 'openai')
watch(showRefine, open => { if (open) fetchAiStatus() })
const refineOverlayMousedownOnBg = ref(false)
const refineInstruction = ref('')
const showInstructionModal = ref(false)
const refineDirectPrompt = ref(null)          // null = via VLM, string = bypass
const refineDirectNegativePrompt = ref('')    // negative prompt for direct submission
const refineDirectPromptSource = ref('')      // 'inversion' | 'inversion-prose' | ''
const refineInspireContext = ref(null)        // inspire_context passed from InspirePanel
const refinedPrompt = ref('')
const refining = ref(false)
let refineAbortController = null

// ── Refine settings ────────────────────────────────────────────────────────────
const refineTemp = ref(0.7)
// On an external server the temperature starts as "the server's default":
// nothing is sent, so the server samples as it was started (Lemonade runs
// Gemma 4 with --temp 1.0), and the slider shows that value when the server
// tells it. Moving the slider sends that value instead.
const refineTempOverride = ref(false)
const refineServerTemp = computed(() => {
  const t = refineRoute.value?.sampling?.temperature
  return typeof t === 'number' ? t : null
})
const refineTempIsServerDefault = computed(() => refineExternal.value && !refineTempOverride.value)
watch([refineTempIsServerDefault, refineServerTemp], ([useDefault, t]) => {
  if (useDefault && t !== null) refineTemp.value = t
}, { immediate: true })
const refineDivergence = ref(0)        // 0.0〜1.0: Transmute (mutate style away from references)
const refineMutationTags = ref([])     // mutation tags sampled by the backend
const refineVariationCount = ref(1)    // natural style: prose pass fan-out (1〜3)
const refineProseParagraphs = ref(5)   // natural style: Visual Script length (3〜7)
const refineVariants = ref([])         // [{positive, temperature}] extra fan-out variants
const refineEmotionShift = ref('')     // target emotion dimension ('' = off)
const imageRoles = ref(new Map())      // sha256 → 'both' | 'style' | 'content'

const REFINE_EMOTIONS = [
  'loneliness', 'nostalgia', 'ephemeral', 'melancholy', 'serenity', 'wonder',
  'joy', 'tension', 'warmth', 'mystery', 'desolation', 'vitality',
]

const _ROLE_CYCLE = { both: 'style', style: 'content', content: 'both' }
const _ROLE_ICONS = { both: '🖼️', style: '🎨', content: '🧍' }

function cycleImageRole(sha) {
  const next = new Map(imageRoles.value)
  next.set(sha, _ROLE_CYCLE[next.get(sha) || 'both'])
  imageRoles.value = next
}

function imageRoleIcon(sha) {
  return _ROLE_ICONS[imageRoles.value.get(sha) || 'both']
}

function applyRefineVariant(variant) {
  positivePrompt.value = variant.positive
  refinedPrompt.value = variant.positive
}
const refineNumCtx = ref(16384)
const refineStyle = ref('natural')           // 'natural' | 'danbooru' | 'detailed' | 'moss'
const refineInstructionMode = ref('basic')   // 'none' | 'basic' | 'enhanced'
const refineNegative = ref(false)
const refineSuppressConflict = ref(false)
// moss = MOSS-Image. 'caption' and 'layout' are written from the scene sheet
// like the detailed style; 'tags' is the danbooru call put in MOSS order.
const refineMossFormat = ref('caption')   // 'caption' | 'layout' | 'tags'
const refineMoss = computed(() => refineStyle.value === 'moss')
const refineMossLayout = computed(() => refineMoss.value && refineMossFormat.value === 'layout')
// detailed = the Krea 2 visual script: it reads the picture, not WD14 tags,
// writes no negative, and needs the medium stated (Krea 2 drifts to a photo).
// MOSS-Image's caption and layout use the same sheet, so they count here too.
const refineKrea = computed(() =>
  refineStyle.value === 'detailed' || (refineMoss.value && refineMossFormat.value !== 'tags'))
const refineVisualMedium = ref('')   // '' = from the reference | 'anime' | 'photo'
// Several references: 'merge' fuses their people into one cast, 'coexist'
// keeps every person from every image (the Showrunner, 2026-10-21).
const refineCombineMode = ref('merge')
// The world: 'blend' restates the references; 'fuse' draws WD14 tags as
// ingredients that transform the scene, with the divergence dial as chaos.
const refineWorldMode = ref('blend')
// Hand the references' top WD14 tags to the sheet reader as a recommendation
// of what is distinctive — a sheet read without them came out plain.
const refineWd14Hints = ref(false)
// How far the sheet is staged after it is read (the Showrunner, 2026-11-01):
// 'read' as read | 'move' the reference's action caught mid-movement, with a
// reason | 'restage' the same people and place, a different, larger action.
const refineStaging = ref('move')
// What happens to the objects after staging: 'keep' / 'simplify' / 'elaborate'.
const refineProps = ref('keep')
// Hints under this WD14 confidence are removed in code before the reader sees them.
const refineWd14HintMinScore = ref(0.5)
const refineChaosOn = computed(() => !refineKrea.value || refineWorldMode.value === 'fuse')
// The scene sheet the detailed style wrote from, editable on screen. Each
// version the server returns is kept so a retake can be undone.
const refineSheet = ref(null)
const refineSheetHistory = ref([])
const refineSheetLocked = ref([])
const refineSheetInstruction = ref('')
// 'read' = read the picture, 'rewrite' = write again from the edited sheet,
// 'retake' = apply a spoken retake to the sheet first
const refineSheetMode = ref('read')
const refineSheetTab = ref('hand')            // 'hand' = edit the boxes | 'words' = say it | 'directions'
// The sheet as the server last returned it, to tell unsaved edits.
const refineSheetBaseline = ref('')
const refineSheetDirty = computed(() =>
  !!refineSheet.value && JSON.stringify(refineSheet.value) !== refineSheetBaseline.value)
// What the last fusion or retake changed (from the thinking stream).
const refineSheetChanges = ref([])
// Also every tag the run left out, placed or kept unclassified — nothing the
// tagger read leaves without being said (the Showrunner, 2026-10-31).
const _SHEET_CHANGE_RE = /^\[(changed|fused|locked, not changed|ingredient not used|ingredients from [^\]]+|placed|unclassified[^\]]*|WD14 left out|WD14 hints not used by the reader|left out of the fusion|removed by the conflict check|check|staged|staging[^\]]*|props[^\]]*|mix[^\]]*|mixed|reconstructed|reconstruction[^\]]*|not in the script[^\]]*)\]/
// The steps of the Krea card, numbered as they are shown.
const kreaStepNo = key => {
  const steps = ['medium', ...(selectedCount.value >= 2 ? ['combine'] : []), 'world', 'staging', 'props', 'hints',
    ...(refineMossLayout.value ? [] : ['length'])]
  return '①②③④⑤⑥⑦'[steps.indexOf(key)] || ''
}
function sheetPathLabel(path) {
  const m = /^subjects\.(\d+)$/.exec(path)
  return m ? t('refine.sheet.person', { n: Number(m[1]) + 1 }) : t(`refine.sheet.box.${path}`)
}
let _refineSheetRun = null
function rewriteFromSheet() {
  _refineSheetRun = { sheet: refineSheet.value }
  refineSheetMode.value = 'rewrite'
  runRefine()
}
function retakeSheet() {
  if (!refineSheetInstruction.value.trim()) return
  _refineSheetRun = {
    sheet: refineSheet.value,
    sheet_instruction: refineSheetInstruction.value,
    locked: refineSheetLocked.value,
  }
  refineSheetMode.value = 'retake'
  runRefine()
}
function undoSheet() {
  if (refineSheetHistory.value.length) refineSheet.value = refineSheetHistory.value.pop()
}
// Directions: the model proposes, one lens per call, each held to its boxes;
// the Showrunner picks one and the prompt is written from it.
const DIRECTION_KINDS = ['light', 'camera', 'moment', 'world']
const refineDirectionKinds = ref([...DIRECTION_KINDS])
// Cards: { kind, title, direction, sheet, changed, refused, outside, from } or
// { kind, failed: true, reason }. `from` is the sheet they were proposed for.
const refineDirections = ref([])
const refineDirecting = ref(false)
const refineDirectingKind = ref('')
const refineDirectionsError = ref('')
// Titles already proposed for this sheet, per lens: a second try goes elsewhere.
const refineDirectionAvoid = ref({})
const directionStale = card => !!card.from && card.from !== JSON.stringify(refineSheet.value)
function resetDirections() {
  refineDirections.value = []
  refineDirectionAvoid.value = {}
  refineDirectionsError.value = ''
}
function _putDirection(card) {
  const i = refineDirections.value.findIndex(c => c.kind === card.kind)
  if (i >= 0) refineDirections.value.splice(i, 1, card)
  else refineDirections.value.push(card)
}
async function proposeDirections(kinds) {
  if (!refineSheet.value || refineDirecting.value || !kinds.length) return
  refineDirecting.value = true
  refineDirectionsError.value = ''
  const from = JSON.stringify(refineSheet.value)
  try {
    const res = await fetch('/api/ai/refine/directions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sheet: refineSheet.value,
        kinds,
        locked: refineSheetLocked.value,
        instruction: refineInstruction.value,
        avoid: refineDirectionAvoid.value,
        temperature: refineTempIsServerDefault.value ? null : refineTemp.value,
        num_ctx: refineNumCtx.value,
      }),
    })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const { job_id } = await res.json()
    const stream = await fetch(`/api/ai/refine/${job_id}/stream`)
    if (!stream.ok || !stream.body) throw new Error(`Stream HTTP ${stream.status}`)
    const reader = stream.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() ?? ''
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue
        let evt
        try { evt = JSON.parse(line.slice(6)) } catch { continue }
        if (evt.type === 'phase') refineDirectingKind.value = evt.kind || ''
        else if (evt.type === 'direction') {
          _putDirection({ ...evt, from })
          const seen = refineDirectionAvoid.value[evt.kind] || []
          if (evt.title && !seen.includes(evt.title)) {
            refineDirectionAvoid.value = { ...refineDirectionAvoid.value, [evt.kind]: [...seen, evt.title] }
          }
        } else if (evt.type === 'direction_failed') _putDirection({ ...evt, failed: true, from })
        else if (evt.type === 'error') refineDirectionsError.value = evt.message || t('refine.error')
      }
    }
  } catch (e) {
    refineDirectionsError.value = e?.message || t('refine.error')
  } finally {
    refineDirecting.value = false
    refineDirectingKind.value = ''
  }
}
function takeDirection(card) {
  if (!card.sheet || refining.value) return
  refineSheetHistory.value.push(refineSheet.value)
  refineSheet.value = card.sheet
  rewriteFromSheet()
}
const refineAutoSubmit = ref(false)
const refineBatchCount = ref(1)
const refineWorkflow = ref('')
const refinePosNodeId = ref('')
const refineNegNodeId = ref('')
const refineUseSeed = ref(false)

// Seed of the first reference image (used for display when use_ref_seed is ON)
const refFirstImageSeed = computed(() => {
  if (!refineUseSeed.value) return null
  const firstSha = [...selectedIds.value][0]
  if (!firstSha) return null
  const img = images.value.find(i => i.sha256 === firstSha)
  return img?.model_info?.seed ?? null
})

// ── Refine streaming state ─────────────────────────────────────────────────────
const randomCount = ref(3)
const pinnedShas = ref(new Set())
const imageWeights = ref(new Map())   // Map<sha256, number>  0–100 (integer)
const refinePhase = ref('')             // '' | 'llm' | 'comfy' | 'done'
// One forging run is a work package: the prompt job and the render it queues
// share this label. It is how the screen finds the whole run again after a
// reload, and how Cancel calls all of it off. The spooler owns it — nothing
// about a run is kept in localStorage.
const refineGroupId = ref(null)
const refinePromptJobId = ref(null)     // PROMPT lane job ID (the refinement itself)
const refinePromptJob = computed(() =>  // reactive reference from jobsMap
  refinePromptJobId.value ? (jobsMap.value.get(refinePromptJobId.value) ?? null) : null
)
const refineGenJobId = ref(null)        // ComfyUI job ID dispatched via spooler
const refineGenJob = computed(() =>     // reactive reference from jobsMap
  refineGenJobId.value ? (jobsMap.value.get(refineGenJobId.value) ?? null) : null
)
const refineStarted = ref(false)
const thinkText = ref('')
const thinkOpen = ref(false)
const streamingText = ref('')
const positivePrompt = ref('')
const negativePromptText = ref('')
const refineTagFormat = ref('underscore') // 'space' | 'underscore'

// A MOSS-Image layout is JSON: its keys have underscores ("bbox_format"), and
// the model reads it as one line. Copied and sent untouched; shown indented.
const isMossLayout = text => typeof text === 'string' && text.startsWith('{"summary":')
function fmtPrompt(text) {
  if (!text || isMossLayout(text)) return text
  return refineTagFormat.value === 'space' ? text.replace(/_/g, ' ') : text
}
function viewPrompt(text) {
  if (!isMossLayout(text)) return fmtPrompt(text)
  try { return JSON.stringify(JSON.parse(text), null, 2) } catch { return text }
}
const comfyProgress = ref({ value: 0, max: 0, node: '' })
const comfyExecuting = ref('')
const comfyGeneratedImages = ref([])   // sha256 list of saved generated images
const refineErrorMsg = ref('')
const proseMissing = ref(false)
const removedTags = ref([])
const refinePhaseCode = ref('')
const refinePhaseN = ref(0)       // a repeating step's pass number ("2 of 6")
const refinePhaseTotal = ref(0)

// How many references the sheet reader will actually open: a 0% one is not read.
const refineReadCount = computed(() => {
  const shas = [...selectedIds.value].slice(0, 6)
  const live = shas.filter(s => (imageWeights.value.get(s) ?? 50) > 0)
  return Math.max(1, (live.length || shas.length))
})

// Every phase the refine job reports, in the order it reports them. **One
// list.** The step counter, the total and the stepper all read from here, so
// they cannot drift — the counter and the total used to be two separate pieces
// of arithmetic, and `buildingPrompt`, `placingHints` and `mergingSheets` were
// in neither, so the counter blanked out whenever one of them ran.
const refineStepOrder = computed(() => {
  const o = ['loadingImages']
  if (refineInstructionMode.value === 'enhanced') o.push('translatingInstruction')
  if (refineSuppressConflict.value && !refineKrea.value) o.push('analyzingConflicts')
  o.push('buildingPrompt')
  // The chaos dial samples foreign tags — but only where WD14 still drives the
  // prompt; the sheet styles spend it on a fusion instead.
  if (refineDivergence.value > 0 && !refineKrea.value) o.push('mutatingTags')
  if (refineStyle.value === 'natural') {
    o.push('writingTags', 'writingDescription')
  } else if (refineKrea.value) {
    if (refineSheetMode.value === 'read') {
      o.push('readingScene')
      if (refineWorldMode.value === 'fuse') o.push('fusingWorlds')
    }
    if (refineSheetMode.value === 'retake') o.push('patchingScene')
    // Staging, the objects, the leftover tags and the last look are one call
    // (prompt/shaping.py). The last look runs alone only when something else —
    // a merge, a fusion, a retake — changed the sheet.
    // Several references are mixed by their features in the same call (prompt/mix.py).
    const shaping = refineSheetMode.value === 'read'
      && (refineReadCount.value > 1 || refineWd14Hints.value || refineStaging.value !== 'read'
          || refineProps.value !== 'keep')
    if (shaping) o.push('shapingScene')
    else if ((refineSheetMode.value === 'read' && (refineReadCount.value > 1 || refineWorldMode.value === 'fuse'))
      || refineSheetMode.value === 'retake') o.push('reconstructingScene')
    o.push(refineMossLayout.value ? 'buildingLayout' : 'writingDescription')
  } else {
    o.push('generatingPrompt')
  }
  o.push('parsingOutput')
  if (refineAutoSubmit.value) o.push('queuingGeneration')
  return o
})

// A retry is the same step run again, not a step of its own.
// Staging on its own is the shaping call's fallback, when its staging part could not be read.
const REFINE_PHASE_ALIAS = { refiningDescription: 'writingDescription', stagingScene: 'shapingScene' }
const refineStepIndex = computed(() => {
  const code = REFINE_PHASE_ALIAS[refinePhaseCode.value] || refinePhaseCode.value
  return refineStepOrder.value.indexOf(code)
})
const refineCurrentStep = computed(() => refineStepIndex.value + 1)
const refineTotalSteps = computed(() => refineStepOrder.value.length)

const refineSteps = computed(() => {
  const at = refineStepIndex.value
  return refineStepOrder.value.map((code, i) => ({
    code,
    state: at < 0 ? 'todo' : i < at ? 'done' : i === at ? 'now' : 'todo',
  }))
})

const refineHairTags = ref([])
const refineSubjectTags = ref([])
const refineClothingTags = ref([])
const refineAccessoryTags = ref([])
const refinePoseTags = ref([])
const refineExpressionTags = ref([])
const refineBackgroundTags = ref([])
const refineObjectTags = ref([])
const refineLightingTags = ref([])
const refineInjectedLiterals = ref([])
const refineWd14Analysis = ref(null)   // { common_tags, common_total, common_selected, unique_by_image }
const refineCommonRatio = ref(0.3)     // 0.0〜1.0
const refineUniqueCount = ref(20)      // 固有タグ数/画像@100%重み
const workflows = ref([])

// ── The studio's choices, kept between visits ────────────────────────────────
//
// The Showrunner (2026-11-02): "I want the forging studio to remember its
// choices, Krea2 and so on". Picking the output style, the medium, the staging
// and the
// workflow again every visit is work she already did.
//
// Only the dials are kept — never the instruction, the sheet, a direct prompt or
// anything about a run. Those belong to one picture, and the spooler is what
// remembers a run. One JSON blob rather than a key apiece, and a private window
// or blocked site data simply means the defaults.
const REFINE_PREFS_KEY = 'ranbell.refinePrefs.v1'
const REFINE_PREFS = {
  style: refineStyle, mossFormat: refineMossFormat, instructionMode: refineInstructionMode,
  negative: refineNegative, suppressConflict: refineSuppressConflict,
  visualMedium: refineVisualMedium, combineMode: refineCombineMode,
  worldMode: refineWorldMode, wd14Hints: refineWd14Hints, staging: refineStaging,
  propsMode: refineProps,
  wd14HintMinScore: refineWd14HintMinScore, temp: refineTemp,
  tempOverride: refineTempOverride, numCtx: refineNumCtx, divergence: refineDivergence,
  variationCount: refineVariationCount, proseParagraphs: refineProseParagraphs,
  emotionShift: refineEmotionShift, commonRatio: refineCommonRatio,
  uniqueCount: refineUniqueCount, autoSubmit: refineAutoSubmit,
  batchCount: refineBatchCount, workflow: refineWorkflow, posNodeId: refinePosNodeId,
  negNodeId: refineNegNodeId, useSeed: refineUseSeed, tagFormat: refineTagFormat,
}

function loadRefinePrefs() {
  let saved = null
  try {
    saved = JSON.parse(localStorage.getItem(REFINE_PREFS_KEY) || 'null')
  } catch { return }   // private window, blocked site data, or a corrupt blob
  if (!saved || typeof saved !== 'object') return
  for (const [key, r] of Object.entries(REFINE_PREFS)) {
    const v = saved[key]
    // A saved value of another shape is a setting that has changed meaning
    // since it was written; the default is the better answer than a cast.
    if (v !== undefined && v !== null && typeof v === typeof r.value) r.value = v
  }
}
loadRefinePrefs()

watch(
  () => Object.fromEntries(Object.entries(REFINE_PREFS).map(([k, r]) => [k, r.value])),
  (snapshot) => {
    try { localStorage.setItem(REFINE_PREFS_KEY, JSON.stringify(snapshot)) } catch { /* private window */ }
  },
)

// ── Lightbox ──────────────────────────────────────────────────────────────────
const showLightbox = ref(false)
const lbZoom = ref(1)
const lbPanX = ref(0)
const lbPanY = ref(0)
const lbDragging = ref(false)
const lbImageRef = ref(null)
let lbDragOrigin = { x: 0, y: 0 }
let lbPanOrigin = { x: 0, y: 0 }
const lbContainerRef = ref(null)
const lbImgReady = ref(true)
let _lbImgReadyTimer = null

function _markImgReady() {
  lbImgReady.value = true
  clearTimeout(_lbImgReadyTimer)
  _lbImgReadyTimer = null
}
function _markImgPending() {
  lbImgReady.value = false
  clearTimeout(_lbImgReadyTimer)
  _lbImgReadyTimer = setTimeout(_markImgReady, 5000)
}

function lbFitZoom(imgEl) {
  if (imgEl?.naturalWidth && imgEl?.naturalHeight) {
    lbZoom.value = Math.min(window.innerWidth / imgEl.naturalWidth, window.innerHeight / imgEl.naturalHeight)
  }
  lbPanX.value = 0; lbPanY.value = 0
}

async function openLightbox() {
  showLightbox.value = true
  lbZoom.value = 1; lbPanX.value = 0; lbPanY.value = 0
  await nextTick()
  lbContainerRef.value?.focus()
  if (lbImageRef.value?.complete && lbImageRef.value?.naturalWidth) {
    _markImgReady()
    lbFitZoom(lbImageRef.value)
  }
}

function closeLightbox() { showLightbox.value = false }

function lbOnWheel(e) {
  const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15
  const newZoom = Math.max(0.1, Math.min(10, lbZoom.value * factor))
  const rect = e.currentTarget.getBoundingClientRect()
  const mx = e.clientX - rect.width / 2
  const my = e.clientY - rect.height / 2
  lbPanX.value = mx - (mx - lbPanX.value) * (newZoom / lbZoom.value)
  lbPanY.value = my - (my - lbPanY.value) * (newZoom / lbZoom.value)
  lbZoom.value = newZoom
}

function lbOnMousedown(e) {
  if (e.button !== 0) return
  lbDragging.value = true
  lbDragOrigin = { x: e.clientX, y: e.clientY }
  lbPanOrigin = { x: lbPanX.value, y: lbPanY.value }
}

function lbOnMousemove(e) {
  if (!lbDragging.value) return
  lbPanX.value = lbPanOrigin.x + e.clientX - lbDragOrigin.x
  lbPanY.value = lbPanOrigin.y + e.clientY - lbDragOrigin.y
}

function lbOnMouseup() { lbDragging.value = false }

function lbReset() { lbZoom.value = 1; lbPanX.value = 0; lbPanY.value = 0 }

function lbOnKey(e) {
  if (e.key === 'Escape') closeLightbox()
  else if (e.key === '+' || e.key === '=') lbZoom.value = Math.min(10, lbZoom.value * 1.2)
  else if (e.key === '-') lbZoom.value = Math.max(0.1, lbZoom.value / 1.2)
  else if (e.key === '0') lbReset()
  else if (e.key === 'ArrowLeft') { e.preventDefault(); prevImage() }
  else if (e.key === 'ArrowRight') { e.preventDefault(); nextImage() }
}

// ── Admin ─────────────────────────────────────────────────────────────────────
const showAdmin = ref(false)

function openAdmin() { showAdmin.value = true }

async function runStartupChecks() {
  if (sessionStorage.getItem('startupChecked')) return
  sessionStorage.setItem('startupChecked', '1')
  try {
    const [statsRes, vocabRes, healthRes] = await Promise.all([
      fetch('/api/admin/stats'),
      fetch('/api/admin/invoke/vocab-status'),
      fetch('/api/health/detail'),
    ])
    const stats  = statsRes.ok  ? await statsRes.json()  : null
    const vocab  = vocabRes.ok  ? await vocabRes.json()  : null
    const health = healthRes.ok ? await healthRes.json() : null

    const ollamaOk  = health?.ollama?.ok === true
    const wd14Ready = stats?.wd14?.model_ok && stats?.wd14?.tags_ok
    const vocabDone = vocab?.imported === true
    const wfCount   = health?.comfyui?.workflows?.length ?? 0

    if (wd14Ready && !vocabDone && ollamaOk) {
      fetch('/api/admin/invoke/import-wd14-vocab', { method: 'POST' })
    }

    if (!ollamaOk || !wd14Ready || !vocabDone) {
      showAdmin.value = true
    }

    if (wfCount === 0) {
      showToast(t('toast.noWorkflows'), 'error', 8000)
    }
  } catch (e) {
    console.warn('Startup checks failed:', e)
  }
}

function copyWd14Tags() {
  if (!selected.value?.wd14_tags?.length) return
  copyToClipboard(selected.value.wd14_tags.join(', '))
  wd14Copied.value = true
  setTimeout(() => { wd14Copied.value = false }, 1500)
}

async function resetAI(sha256s) {
  await fetch('/api/ai/reset', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sha256s }),
  })
  images.value = images.value.map(img =>
    sha256s.includes(img.sha256)
      ? { ...img, embedding_status: 'pending', wd14_tags: [] }
      : img
  )
  if (selected.value && sha256s.includes(selected.value.sha256)) {
    selected.value = { ...selected.value, embedding_status: 'pending', wd14_tags: [] }
  }
}

let observer = null
let searchTimer = null

// ── Similar search ────────────────────────────────────────────────────────────
const similarSource = ref(null)   // source image doc when in similar mode
const similarThumbHover = ref(false)
const similarLoading = ref(false)
const colorSimilarLoading = ref(false)

async function findSimilar(img) {
  similarLoading.value = true
  selected.value = null
  try {
    const res = await fetch('/api/ai/similar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sha256: img.sha256, n_results: 48 }),
    })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    similarSource.value = img
    images.value = data.results
    total.value = images.value.length
    hasMore.value = false
    nextCursor.value = null
    mainEl.value?.scrollTo({ top: 0, behavior: 'smooth' })
  } catch (e) {
    console.error('Similar search error:', e)
  } finally {
    similarLoading.value = false
  }
}

async function findSimilarColor(img) {
  colorSimilarLoading.value = true
  selected.value = null
  try {
    const res = await fetch(`/api/images/color-like/${img.sha256}?limit=100`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    similarSource.value = { ...img, _colorMode: true }
    images.value = data.results
    total.value = images.value.length
    hasMore.value = false
    nextCursor.value = null
    mainEl.value?.scrollTo({ top: 0, behavior: 'smooth' })
  } catch (e) {
    console.error('Color similar search error:', e)
  } finally {
    colorSimilarLoading.value = false
  }
}

function clearSimilar() {
  similarSource.value = null
  colorPickActive.value = false
  fetchImages(true)
}

function searchByPaletteColor(hex) {
  selected.value = null
  colorPickHex.value = hex
  doColorPick()
}

async function doColorPick() {
  colorPickLoading.value = true
  try {
    const params = new URLSearchParams({
      hex_color: colorPickHex.value,
      distance: colorPickDistance.value,
      exclude_opposite: colorPickExcludeOpposite.value,
      limit: 100,
    })
    const res = await fetch(`/api/images/color-pick?${params}`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    similarSource.value = { _colorPickMode: true, _hex: colorPickHex.value }
    images.value = data.results
    total.value = images.value.length
    hasMore.value = false
    nextCursor.value = null
    colorPickActive.value = true
    mainEl.value?.scrollTo({ top: 0, behavior: 'smooth' })
  } catch (e) {
    console.error('Color pick error:', e)
  } finally {
    colorPickLoading.value = false
  }
}

// ── Raw Metadata Modal ─────────────────────────────────────────────────────────
const rawMetadataModal = ref({ open: false, loading: false, error: null, sha256: null, sections: [], expanded: {} })

async function openRawMetadata(sha256) {
  rawMetadataModal.value = { open: true, loading: true, error: null, sha256, sections: [], expanded: {} }
  try {
    const res = await fetch(`/api/images/${sha256}/raw-metadata`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    rawMetadataModal.value.sections = data.sections
    // JSON sections default to collapsed
    const expanded = {}
    for (const sec of data.sections) {
      expanded[sec.key] = sec.type !== 'json'
    }
    rawMetadataModal.value.expanded = expanded
  } catch (e) {
    rawMetadataModal.value.error = t('detail.rawMetaLoadError') + ': ' + e.message
  } finally {
    rawMetadataModal.value.loading = false
  }
}

// ── Similarity Graph ───────────────────────────────────────────────────────────
const showSimilarityGraph = ref(false)
const graphLoading = ref(false)
const graphData = ref(null)
const graphRootSha = ref(null)
const graphCanvasRef = ref(null)
const graphDepth = ref(2)
const graphNeighbors = ref(6)
let _graphSourceImg = null

async function openSimilarityGraph(img) {
  selected.value = null
  graphLoading.value = true
  graphRootSha.value = img.sha256
  _graphSourceImg = img
  showSimilarityGraph.value = true
  graphData.value = null
  try {
    const res = await fetch(`/api/ai/graph/${img.sha256}?neighbors=${graphNeighbors.value}&depth=${graphDepth.value}`)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    graphData.value = await res.json()
  } catch (e) {
    console.error('Graph fetch error:', e)
    showToast(t('detail.graphLoadError'), 'error')
    showSimilarityGraph.value = false
  } finally {
    graphLoading.value = false
  }
}

watch([graphDepth, graphNeighbors], () => {
  if (_graphSourceImg && showSimilarityGraph.value) openSimilarityGraph(_graphSourceImg)
})

function closeSimilarityGraph() {
  showSimilarityGraph.value = false
  graphData.value = null
  graphRootSha.value = null
  _graphSourceImg = null
}

function openImageFromOracle(sha256) {
  showInvoke.value = false
  const img = images.value.find(i => i.sha256 === sha256)
  if (img) {
    selectImage(img)
  } else {
    fetch(`/api/images/${sha256}`)
      .then(r => r.ok ? r.json() : null)
      .then(doc => { if (doc) selected.value = doc })
      .catch(() => {})
  }
}

function navigateToGraphNode(sha256) {
  const img = images.value.find(i => i.sha256 === sha256)
  if (img) {
    selectImage(img)
  } else {
    fetch(`/api/images/${sha256}`)
      .then(r => r.ok ? r.json() : null)
      .then(doc => { if (doc) selected.value = doc })
      .catch(() => {})
  }
}

// ── Graph Clustering (Union-Find) ──────────────────────────────────────────────
const CLUSTER_THRESHOLD = 0.95   // edges above this score → same cluster

function _buildClusters(nodes, edges) {
  const parent = Object.fromEntries(nodes.map(n => [n.sha256, n.sha256]))
  function find(x) { return parent[x] === x ? x : (parent[x] = find(parent[x])) }
  function union(a, b) { const ra = find(a), rb = find(b); if (ra !== rb) parent[ra] = rb }

  edges.forEach(e => {
    if (e.score >= CLUSTER_THRESHOLD && parent[e.source] !== undefined && parent[e.target] !== undefined)
      union(e.source, e.target)
  })

  const nodeMap = Object.fromEntries(nodes.map(n => [n.sha256, n]))
  const groups = {}
  nodes.forEach(n => { const r = find(n.sha256); (groups[r] = groups[r] || []).push(n.sha256) })

  const clusterMap = {}, clusters = {}
  for (const members of Object.values(groups)) {
    const rep = members.find(s => nodeMap[s]?.is_root) || members[0]
    clusters[rep] = { id: rep, members, representative: rep }
    members.forEach(s => { clusterMap[s] = rep })
  }
  return { clusterMap, clusters }
}

function _buildSimData(graphData, clusterMap, clusters, expandedIds) {
  const { nodes, edges } = graphData
  const nodeMap = Object.fromEntries(nodes.map(n => [n.sha256, n]))
  const simNodes = [], processed = new Set()

  for (const node of nodes) {
    const cid = clusterMap[node.sha256]
    const cluster = clusters[cid]
    if (!cluster) continue
    if (cluster.members.length === 1) {
      const pos = _simNodePositions[node.sha256] || {}
      simNodes.push({ ...node, nodeId: node.sha256, isCluster: false, ...pos })
    } else if (expandedIds.has(cid)) {
      const clusterPos = _simNodePositions[`c_${cid}`] || {}
      const pos = _simNodePositions[node.sha256] || clusterPos
      simNodes.push({ ...node, nodeId: node.sha256, isCluster: false, clusterId: cid, ...pos })
    } else if (!processed.has(cid)) {
      processed.add(cid)
      const rep = nodeMap[cluster.representative]
      const pos = _simNodePositions[`c_${cid}`] || {}
      simNodes.push({
        ...rep, sha256: cluster.representative,
        nodeId: `c_${cid}`, isCluster: true, clusterId: cid,
        count: cluster.members.length,
        is_root: cluster.members.some(s => nodeMap[s]?.is_root),
        ...pos,
      })
    }
  }

  const nodeIdSet = new Set(simNodes.map(n => n.nodeId))
  function getNodeId(sha) {
    const cid = clusterMap[sha]; if (!cid) return sha
    const cl = clusters[cid]
    return (cl.members.length === 1 || expandedIds.has(cid)) ? sha : `c_${cid}`
  }

  const edgeMap = {}
  for (const e of edges) {
    const s = getNodeId(e.source), t = getNodeId(e.target)
    if (s === t || !nodeIdSet.has(s) || !nodeIdSet.has(t)) continue
    const key = [s, t].sort().join('|')
    if (!edgeMap[key] || edgeMap[key].score < e.score)
      edgeMap[key] = { source: s, target: t, score: e.score }
  }
  return { simNodes, simEdges: Object.values(edgeMap) }
}

// ── SSE streaming update throttle (≈15fps to minimize GPU rasterization) ────────
let _pendingTokens = ''
let _pendingThink = ''
let _pendingProgress = null
let _streamingTimerId = null

function _flushStreamingUpdates() {
  if (_pendingTokens) { streamingText.value += _pendingTokens; _pendingTokens = '' }
  if (_pendingThink) { thinkText.value += _pendingThink; _pendingThink = '' }
  if (_pendingProgress) { comfyProgress.value = _pendingProgress; _pendingProgress = null }
}

function _scheduleFlush() {
  if (!_streamingTimerId) {
    _streamingTimerId = setTimeout(() => {
      _streamingTimerId = null
      _flushStreamingUpdates()
    }, 64)
  }
}

// ── Graph Canvas Rendering ─────────────────────────────────────────────────────
const NODE_RADIUS = 40
const ROOT_RADIUS = 64
// Decoded node thumbnails. App.vue never unmounts, so without a cap every
// graph ever opened keeps its bitmaps alive for the whole session.
const IMG_CACHE_MAX = 300
const _imgCache = new Map()
function _imgCachePut(sha, img) {
  if (_imgCache.has(sha)) _imgCache.delete(sha)
  _imgCache.set(sha, img)
  while (_imgCache.size > IMG_CACHE_MAX) _imgCache.delete(_imgCache.keys().next().value)
}
let _graphSim = null
let _graphNodes = []
let _graphLinks = []
let _graphAdjacency = {}      // nodeId -> Set<nodeId>
let _graphHoveredNodeId = null
let _graphClusterMap = {}
let _graphClusters = {}
let _graphExpandedIds = new Set()
let _simNodePositions = {}
let _draggingNode = null
let _dragMoved = false
let _dragStartX = 0       // drag threshold origin
let _dragStartY = 0
const DRAG_THRESHOLD = 4  // px before drag is confirmed
let _pathNodes = new Set()    // nodeIds on highlighted path
let _pathEdges = new Set()    // "a|b" canonical keys on highlighted path
let _hoverPreviewNode = null  // node to show full preview for
let _hoverTimer = null
let _hoverCursorX = 0
let _hoverCursorY = 0

// Context menu for right-click on graph nodes
const graphContextMenu = ref(null)  // { screenX, screenY, node } | null

function closeGraphContextMenu() { graphContextMenu.value = null }

function graphCtxHighlightPath() {
  const node = graphContextMenu.value?.node
  closeGraphContextMenu()
  if (!node) return
  _highlightPath(node.nodeId)
  hasActivePath.value = _pathNodes.size > 0
  if (!hasActivePath.value) showToast(t('detail.graphNoPath'), 'info', 2500)
  if (_graphSim?.alpha() < 0.01) _graphSim.alpha(0.05).restart()
}

function graphCtxNavigate() {
  const node = graphContextMenu.value?.node
  closeGraphContextMenu()
  if (!node) return
  navigateToGraphNode(node.sha256)
}

const hasActivePath = ref(false)

function clearGraphPath() {
  _clearPath()
  hasActivePath.value = false
  if (_graphSim?.alpha() < 0.01) _graphSim.alpha(0.02).restart()
}

function _graphNodeAt(x, y) {
  for (const node of _graphNodes) {
    if (!node.x) continue
    const dx = node.x - x, dy = node.y - y
    const nr = node.is_root ? ROOT_RADIUS : NODE_RADIUS
    if (dx * dx + dy * dy <= nr * nr) return node
  }
  return null
}

function _badgeAt(x, y) {
  for (const node of _graphNodes) {
    if (!node.x) continue
    const isExpandedRep = !!node.clusterId && node.sha256 === node.clusterId
    if (!node.isCluster && !isExpandedRep) continue
    const r = node.is_root ? ROOT_RADIUS : NODE_RADIUS
    const bx = node.x + r * 0.68, by = node.y - r * 0.68
    const dx = x - bx, dy = y - by
    if (dx * dx + dy * dy <= 13 * 13) return node
  }
  return null
}

function _savePositions() {
  _graphNodes.forEach(n => { if (n.x) _simNodePositions[n.nodeId] = { x: n.x, y: n.y } })
}

function _clearPath() {
  _pathNodes = new Set()
  _pathEdges = new Set()
}

function _highlightPath(fromNodeId) {
  // Root can be a normal node or a cluster representative — find by is_root flag
  const rootNode = _graphNodes.find(n => n.is_root)
  if (!rootNode) { _clearPath(); return }
  const rootId = rootNode.nodeId
  if (fromNodeId === rootId) { _clearPath(); return }

  // BFS from fromNodeId → rootId using adjacency built from simEdges (nodeId strings)
  const queue = [[fromNodeId]]
  const visited = new Set([fromNodeId])
  let found = null
  while (queue.length && !found) {
    const path = queue.shift()
    const cur = path[path.length - 1]
    if (cur === rootId) { found = path; break }
    for (const nb of (_graphAdjacency[cur] || new Set())) {
      if (!visited.has(nb)) { visited.add(nb); queue.push([...path, nb]) }
    }
  }
  if (!found) { _clearPath(); return }
  _pathNodes = new Set(found)
  _pathEdges = new Set()
  for (let i = 0; i < found.length - 1; i++) {
    _pathEdges.add([found[i], found[i + 1]].sort().join('|'))
  }
}

function _startSim(canvas, data) {
  if (_graphSim) { _graphSim._cleanup?.(); _graphSim.stop(); _graphSim = null }
  if (!canvas || !data) return
  _clearPath()
  _hoverPreviewNode = null
  if (_hoverTimer) { clearTimeout(_hoverTimer); _hoverTimer = null }

  const W = canvas.clientWidth, H = canvas.clientHeight
  canvas.width = W; canvas.height = H
  const ctx = canvas.getContext('2d')

  const { simNodes, simEdges } = _buildSimData(data, _graphClusterMap, _graphClusters, _graphExpandedIds)
  _graphNodes = simNodes
  const idxById = Object.fromEntries(simNodes.map((n, i) => [n.nodeId, i]))
  _graphLinks = simEdges.map(e => ({
    source: idxById[e.source], target: idxById[e.target], score: e.score,
  })).filter(l => l.source !== undefined && l.target !== undefined)

  // Build adjacency for path finding (use nodeId strings before D3 mutates)
  _graphAdjacency = {}
  for (const e of simEdges) {
    if (!_graphAdjacency[e.source]) _graphAdjacency[e.source] = new Set()
    if (!_graphAdjacency[e.target]) _graphAdjacency[e.target] = new Set()
    _graphAdjacency[e.source].add(e.target)
    _graphAdjacency[e.target].add(e.source)
  }

  Promise.all(_graphNodes.map(n => {
    if (_imgCache.get(n.sha256)?.complete) return Promise.resolve()
    return new Promise(resolve => {
      const img = new Image()
      img.onload = img.onerror = () => { _imgCachePut(n.sha256, img); resolve() }
      img.src = `/api/thumbnails/${n.sha256}.webp`
    })
  })).then(() => { if (_graphSim) _graphSim.alpha(0.1).restart() })

  function draw() {
    ctx.clearRect(0, 0, W, H)

    // Edges — draw path-highlighted first (on top), then normal
    for (const link of _graphLinks) {
      const src = typeof link.source === 'object' ? link.source : _graphNodes[link.source]
      const tgt = typeof link.target === 'object' ? link.target : _graphNodes[link.target]
      if (!src?.x || !tgt?.x) continue
      const edgeKey = [src.nodeId, tgt.nodeId].sort().join('|')
      const onPath = _pathEdges.has(edgeKey)
      ctx.beginPath()
      ctx.moveTo(src.x, src.y); ctx.lineTo(tgt.x, tgt.y)
      if (onPath) {
        ctx.strokeStyle = '#fbbf24'
        ctx.lineWidth = 4
      } else {
        const opacity = _pathEdges.size > 0 ? 0.12 : (0.25 + (link.score - 0.5) * 0.6)
        ctx.strokeStyle = `rgba(139,92,246,${opacity.toFixed(2)})`
        ctx.lineWidth = Math.max(1, (link.score - 0.5) * 6)
      }
      ctx.stroke()
    }

    // Nodes
    for (const node of _graphNodes) {
      if (!node.x) continue
      const isRoot = node.is_root
      const isHovered = node.nodeId === _graphHoveredNodeId
      const isExpandedMember = !!node.clusterId
      const isExpandedRep = isExpandedMember && node.sha256 === node.clusterId
      const onPath = _pathNodes.has(node.nodeId)
      const r = isRoot ? ROOT_RADIUS : NODE_RADIUS

      // Outer glow
      if (isRoot || isHovered || isExpandedMember || onPath) {
        ctx.beginPath()
        ctx.arc(node.x, node.y, r + (onPath ? 8 : 5), 0, Math.PI * 2)
        ctx.fillStyle = onPath
          ? 'rgba(251,191,36,0.3)'
          : isRoot
            ? 'rgba(139,92,246,0.3)'
            : isExpandedMember
              ? 'rgba(245,158,11,0.15)'
              : 'rgba(255,255,255,0.12)'
        ctx.fill()
      }

      // Thumbnail (aspect-ratio cover)
      ctx.save()
      ctx.beginPath()
      ctx.arc(node.x, node.y, r, 0, Math.PI * 2)
      ctx.clip()
      const img = _imgCache.get(node.sha256)
      if (img?.complete && img.naturalWidth) {
        const iw = img.naturalWidth, ih = img.naturalHeight
        const scale = Math.max(r * 2 / iw, r * 2 / ih)
        const sw = iw * scale, sh = ih * scale
        ctx.drawImage(img, node.x - sw / 2, node.y - sh / 2, sw, sh)
      } else {
        ctx.fillStyle = '#374151'; ctx.fill()
      }
      // Gray overlay for non-path nodes when path is active
      if (_pathNodes.size > 0 && !onPath) {
        ctx.fillStyle = 'rgba(10,10,15,0.68)'
        ctx.fill()
      }
      ctx.restore()

      // Ring
      ctx.beginPath()
      ctx.arc(node.x, node.y, r, 0, Math.PI * 2)
      if (onPath) {
        ctx.strokeStyle = '#fbbf24'
        ctx.lineWidth = 3
      } else if (node.isCluster) {
        ctx.setLineDash([6, 3])
        ctx.strokeStyle = isHovered ? '#fcd34d' : '#f59e0b'
        ctx.lineWidth = 3
      } else if (isExpandedMember) {
        ctx.setLineDash([4, 3])
        ctx.strokeStyle = isHovered ? '#fcd34d' : '#f59e0b'
        ctx.lineWidth = isExpandedRep ? 3 : 2
      } else {
        ctx.strokeStyle = isRoot ? '#8b5cf6' : (isHovered ? '#ffffff' : '#4b5563')
        ctx.lineWidth = isRoot ? 3 : 1.5
      }
      ctx.stroke()
      ctx.setLineDash([])
    }

    // Badges drawn in a second pass so no node thumbnail can cover them
    for (const node of _graphNodes) {
      if (!node.x) continue
      const isExpandedMemberB = !!node.clusterId
      const isExpandedRepB = isExpandedMemberB && node.sha256 === node.clusterId
      const rB = node.is_root ? ROOT_RADIUS : NODE_RADIUS
      if (node.isCluster) {
        const bx = node.x + rB * 0.68, by = node.y - rB * 0.68, br = 13
        ctx.beginPath(); ctx.arc(bx, by, br, 0, Math.PI * 2)
        ctx.fillStyle = '#f59e0b'; ctx.fill()
        ctx.fillStyle = '#000'; ctx.font = 'bold 11px sans-serif'
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle'
        ctx.fillText(node.count, bx, by)
      } else if (isExpandedRepB) {
        const bx = node.x + rB * 0.68, by = node.y - rB * 0.68, br = 13
        const isHovB = node.nodeId === _graphHoveredNodeId
        ctx.beginPath(); ctx.arc(bx, by, br, 0, Math.PI * 2)
        ctx.fillStyle = isHovB ? '#fcd34d' : '#f59e0b'; ctx.fill()
        ctx.fillStyle = '#000'; ctx.font = 'bold 13px sans-serif'
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle'
        ctx.fillText('×', bx, by)
      }
    }

    // Hover preview popup (drawn last, on top of everything)
    if (_hoverPreviewNode) {
      const pimg = _imgCache.get(_hoverPreviewNode.sha256)
      if (pimg?.complete && pimg.naturalWidth) {
        const PREV_MAX = 260
        const iw = pimg.naturalWidth, ih = pimg.naturalHeight
        const scale = Math.min(PREV_MAX / iw, PREV_MAX / ih)
        const pw = Math.round(iw * scale), ph = Math.round(ih * scale)
        const pad = 8, nameH = 18
        const bw = pw + pad * 2, bh = ph + pad * 2 + nameH

        let bx = _hoverCursorX + 18
        let by = _hoverCursorY - bh / 2
        if (bx + bw > W - 4) bx = _hoverCursorX - bw - 18
        if (by < 4) by = 4
        if (by + bh > H - 4) by = H - bh - 4

        ctx.save()
        ctx.shadowColor = 'rgba(0,0,0,0.6)'
        ctx.shadowBlur = 16
        ctx.fillStyle = 'rgba(15,20,30,0.97)'
        ctx.beginPath()
        ctx.roundRect(bx, by, bw, bh, 10)
        ctx.fill()
        ctx.restore()

        ctx.strokeStyle = 'rgba(139,92,246,0.45)'
        ctx.lineWidth = 1.5
        ctx.beginPath()
        ctx.roundRect(bx, by, bw, bh, 10)
        ctx.stroke()

        ctx.drawImage(pimg, bx + pad, by + pad, pw, ph)

        const name = _hoverPreviewNode.name || ''
        ctx.fillStyle = '#9ca3af'
        ctx.font = '11px sans-serif'
        ctx.textAlign = 'left'
        ctx.textBaseline = 'top'
        ctx.fillText(name.length > 36 ? name.slice(0, 34) + '…' : name, bx + pad, by + pad + ph + 4)
      }
    }
  }

  // ResizeObserver
  const _resizeObserver = new ResizeObserver(() => {
    const newW = canvas.clientWidth, newH = canvas.clientHeight
    if (newW === W && newH === H) return
    _savePositions()
    _startSim(canvas, data)
  })
  _resizeObserver.observe(canvas.parentElement)

  // ── Drag detection (threshold-based, no long-press timer) ──────────────────
  const _onMousedown = e => {
    if (e.button !== 0) return
    // Close any open context menu
    if (graphContextMenu.value) { graphContextMenu.value = null; return }
    const rect = canvas.getBoundingClientRect()
    const node = _graphNodeAt(e.clientX - rect.left, e.clientY - rect.top)
    if (!node) {
      // Click on empty space — clear path if active
      if (_pathNodes.size > 0) { _clearPath(); hasActivePath.value = false }
      if (_graphSim?.alpha() < 0.01) _graphSim.alpha(0.02).restart()
      return
    }
    _draggingNode = node
    _dragMoved = false
    _dragStartX = e.clientX
    _dragStartY = e.clientY
    node.fx = node.x; node.fy = node.y
    _graphSim.alphaTarget(0.15).restart()
    e.preventDefault()
  }
  const _onMousemove = e => {
    if (!_draggingNode) return
    const dx = e.clientX - _dragStartX, dy = e.clientY - _dragStartY
    if (!_dragMoved && (Math.abs(dx) > DRAG_THRESHOLD || Math.abs(dy) > DRAG_THRESHOLD)) {
      _dragMoved = true
    }
    if (_dragMoved) {
      const rect = canvas.getBoundingClientRect()
      _draggingNode.fx = e.clientX - rect.left
      _draggingNode.fy = e.clientY - rect.top
    }
  }
  const _onMouseup = () => {
    if (!_draggingNode) return
    _draggingNode.fx = null; _draggingNode.fy = null
    _graphSim.alphaTarget(0)
    if (_dragMoved) _graphSim.alpha(0.08).restart()  // settle after drag
    _draggingNode = null
  }

  // ── Right-click → context menu ──────────────────────────────────────────────
  const _onContextmenu = e => {
    e.preventDefault()
    const rect = canvas.getBoundingClientRect()
    const node = _graphNodeAt(e.clientX - rect.left, e.clientY - rect.top)
    if (!node) { graphContextMenu.value = null; return }
    const menuW = 224, menuH = 112   // approximate context menu dimensions
    const sx = Math.min(e.clientX, window.innerWidth - menuW - 8)
    const sy = Math.min(e.clientY, window.innerHeight - menuH - 8)
    graphContextMenu.value = { screenX: sx, screenY: sy, node }
  }

  canvas.addEventListener('mousedown', _onMousedown)
  canvas.addEventListener('mousemove', _onMousemove)
  canvas.addEventListener('mouseup', _onMouseup)
  canvas.addEventListener('mouseleave', _onMouseup)
  canvas.addEventListener('contextmenu', _onContextmenu)

  // Boundary force — keep nodes inside canvas
  const _boundaryForce = () => {
    const pad = ROOT_RADIUS + 12
    for (const node of _graphNodes) {
      if (!node.x) continue
      node.x = Math.max(pad, Math.min(W - pad, node.x))
      node.y = Math.max(pad, Math.min(H - pad, node.y))
    }
  }

  // ── Physics — optimised for fast convergence ────────────────────────────────
  _graphSim = forceSimulation(_graphNodes)
    .alphaDecay(0.12)   // was 0.05 → converges ~2.5× faster
    .force('link', forceLink(_graphLinks).id((_, i) => i).distance(d => 180 + (1 - d.score) * 160).strength(0.5))
    .force('charge', forceManyBody().strength(-400))  // was -800 → less repulsion
    .force('center', forceCenter(W / 2, H / 2).strength(0.06))  // was 0.04
    .force('collide', forceCollide(n => (n.is_root ? ROOT_RADIUS : NODE_RADIUS) + 20))
    .force('boundary', _boundaryForce)
    .on('tick', draw)
    .on('end', draw)

  _graphSim._cleanup = () => {
    _resizeObserver.disconnect()
    if (_hoverTimer) { clearTimeout(_hoverTimer); _hoverTimer = null }
    _hoverPreviewNode = null
    canvas.removeEventListener('mousedown', _onMousedown)
    canvas.removeEventListener('mousemove', _onMousemove)
    canvas.removeEventListener('mouseup', _onMouseup)
    canvas.removeEventListener('mouseleave', _onMouseup)
    canvas.removeEventListener('contextmenu', _onContextmenu)
  }
}

watch([graphData, graphCanvasRef], async ([data, canvas]) => {
  if (_graphSim) { _graphSim._cleanup?.(); _graphSim.stop(); _graphSim = null }
  _graphExpandedIds = new Set()
  _simNodePositions = {}
  _clearPath()
  if (data) {
    const { clusterMap, clusters } = _buildClusters(data.nodes, data.edges)
    _graphClusterMap = clusterMap
    _graphClusters = clusters
  }
  if (!data || !canvas) return
  await nextTick()
  _startSim(canvas, data)
}, { flush: 'post' })

watch(showSimilarityGraph, v => {
  if (!v && _graphSim) { _graphSim._cleanup?.(); _graphSim.stop(); _graphSim = null }
})

watch(selected, (img) => {
  if (img?.sha256) loadAlignment(img.sha256)
  if (img?.sha256 && img?.character_id) loadMuseDiaryLink(img.sha256, img.character_id)
  if (img?.sha256 && img?.partner_character_id) loadMuseDiaryLink(img.sha256, img.partner_character_id)
})

function onGraphCanvasClick(e) {
  // Ignore if it was a drag (moved beyond threshold)
  if (_dragMoved) { _dragMoved = false; return }
  // Close context menu on any left-click
  if (graphContextMenu.value) { graphContextMenu.value = null; return }
  const rect = graphCanvasRef.value.getBoundingClientRect()
  const cx = e.clientX - rect.left, cy = e.clientY - rect.top
  // Badge click: expand collapsed cluster or collapse expanded cluster
  const badgeNode = _badgeAt(cx, cy)
  if (badgeNode) {
    _savePositions()
    if (badgeNode.isCluster) _graphExpandedIds.add(badgeNode.clusterId)
    else _graphExpandedIds.delete(badgeNode.clusterId)
    _startSim(graphCanvasRef.value, graphData.value)
    return
  }
  const node = _graphNodeAt(cx, cy)
  if (!node) {
    // Click on empty space → clear path highlight
    if (_pathEdges.size > 0) { _clearPath(); hasActivePath.value = false; if (_graphSim?.alpha() < 0.01) _graphSim.alpha(0.02).restart() }
    return
  }
  // Note: single-click on nodes no longer navigates — use right-click menu
}

function onGraphCanvasHover(e) {
  if (_draggingNode) return
  const rect = graphCanvasRef.value.getBoundingClientRect()
  const cx = e.clientX - rect.left, cy = e.clientY - rect.top
  _hoverCursorX = cx; _hoverCursorY = cy
  const node = _graphNodeAt(cx, cy)
  const newId = node?.nodeId ?? null

  // Update cursor position for preview redraws (only if sim is already ticking)
  if (_hoverPreviewNode && _graphSim?.alpha() < 0.01) _graphSim.alpha(0.01).restart()

  if (newId !== _graphHoveredNodeId) {
    _graphHoveredNodeId = newId
    // Cursor: context-menu for normal nodes, pointer for clusters, default otherwise
    graphCanvasRef.value.style.cursor = node
      ? (node.isCluster || node.clusterId ? 'pointer' : 'context-menu')
      : 'default'

    // Reset hover preview
    _hoverPreviewNode = null
    if (_hoverTimer) { clearTimeout(_hoverTimer); _hoverTimer = null }
    if (node) {
      _hoverTimer = setTimeout(() => {
        _hoverPreviewNode = node
        if (_graphSim?.alpha() < 0.01) _graphSim.alpha(0.015).restart()
      }, 400)  // was 650ms
    }

    if (_graphSim && _graphSim.alpha() < 0.01) _graphSim.alpha(0.015).restart()
  }
}

// ── Computed ──────────────────────────────────────────────────────────────────
const activeTags = computed(() => Object.entries(tagsFilter.value).filter(e => e[1] === 'include').map(e => e[0]))
const isSearchMode = computed(() => !!searchQuery.value || !!Object.keys(tagsFilter.value).length || !!similarSource.value || !!activeModels.value.length || colorPickActive.value || !!starFilter.value || !!videoFilter.value || categoryFilter.value !== 'all' || alignMinFilter.value !== null || !!activeCharacter.value)
const effectiveQuery = computed(() => searchQuery.value || activeTags.value[0] || '')
const selectedCount = computed(() => selectedIds.value.size)

// ── Fetch helpers ─────────────────────────────────────────────────────────────
async function fetchImages(reset = false) {
  if (loading.value) return
  if (!reset && !hasMore.value) return
  loading.value = true
  // On reset, keep the old list on screen until the new page arrives — clearing
  // here would blank the gallery and clamp scrollTop to 0 for the whole fetch
  // (up to 30s under Qdrant load). The list is replaced on arrival instead.
  if (reset) { nextCursor.value = null; hasMore.value = true }
  try {
    if (searchMode.value === 'semantic' && searchQuery.value) {
      const res = await fetch('/api/ai/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: searchQuery.value, sort: sortOrder.value }),
      })
      const data = await res.json()
      images.value = data.results || []
      total.value = images.value.length
      hasMore.value = false
      fetchAlignmentsForImages(images.value)
      if (reset) mainEl.value?.scrollTo({ top: 0 })
    } else {
      const params = new URLSearchParams({ limit: LIMIT, sort: sortOrder.value })
      if (nextCursor.value) params.set('cursor', nextCursor.value)
      if (searchQuery.value) params.set('q', searchQuery.value)
      const includes = [], excludes = []
      for (const [k, v] of Object.entries(tagsFilter.value)) {
        if (v === 'include') includes.push(k)
        else if (v === 'exclude') excludes.push(k)
      }
      if (includes.length) { params.set('tags_include', includes.join(',')); }
      if (excludes.length) { params.set('tags_exclude', excludes.join(',')); }
      if (includes.length > 1) params.set('tag_logic', tagLogic.value)
      if (activeDir.value !== null) params.set('dir', activeDir.value)
      if (activeModels.value.length) params.set('models', activeModels.value.join(','))
      if (activeCharacter.value) params.set('character_id', activeCharacter.value)
      if (starFilter.value) params.set('star_min', starFilter.value)
      if (videoFilter.value) params.set('video', videoFilter.value)
      if (categoryFilter.value !== 'all') params.set('category', categoryFilter.value)
      if (showDrafts.value) params.set('include_drafts', 'true')
      if (alignMinFilter.value !== null) params.set('align_min', alignMinFilter.value)
      // Only on the first page: date_seek picks the starting point, and the
      // cursor carries the position from there. Sending both lets the seek
      // override the cursor and re-serve the first page forever.
      if (!nextCursor.value && sliderTimestamp.value
          && ['newest', 'oldest'].includes(sortOrder.value)) {
        params.set('date_seek', new Date(sliderTimestamp.value).toISOString())
      }
      const res = await fetch(`/api/images?${params}`)
      const data = await res.json()
      if (reset) {
        // The list is replaced, so the alignment records behind it are dead
        // weight. Cleared here rather than at the top of the fetch so the cards
        // on screen keep their badges until the new page actually lands.
        alignmentCache.value.clear()
        images.value = data.images
        mainEl.value?.scrollTo({ top: 0 })
      } else {
        images.value.push(...data.images)
      }
      total.value = data.total
      nextCursor.value = data.next_cursor
      hasMore.value = !!data.next_cursor
      fetchAlignmentsForImages(data.images || [])
      if (data.available_tags?.length) {
        modelFilteredTagSet.value = new Set(data.available_tags)
      } else {
        modelFilteredTagSet.value = null
      }
    }
  } catch (err) {
    // **The backend is down or restarting (2026-09-21).** There was no catch here,
    // so a failed page left `hasMore` true and `finally` re-armed the sentinel —
    // and because an empty gallery keeps the sentinel in view, the two chased each
    // other as fast as the network allowed (live: a wall of
    // `GET /api/images?limit=100 502` in the nginx log). Stop paginating, hand the
    // watching to the readiness monitor, and let the ready-transition resync
    // refill the gallery.
    hasMore.value = false
    if (backendStatus.value === 'ready') backendStatus.value = 'connecting'
    ensureBackendReadinessMonitor()
  } finally {
    loading.value = false
    // Re-check the sentinel: IntersectionObserver only fires on state change,
    // so a fetch skipped while loading would otherwise stall pagination.
    nextTick(() => maybeFetchNext())
  }
}

function maybeFetchNext() {
  // Never paginate while the backend is unreachable — see the catch in
  // `fetchImages`. `resyncAll` refills the gallery when it comes back.
  if (backendStatus.value !== 'ready') return
  if (sentinelVisible.value && !loading.value && hasMore.value) fetchImages()
}

// **A picture that did not load, retried a few times and then left alone.**
// `@error` on a freshly generated image fired into a handler that did not exist
// (the name was in the template and nowhere else), so a miss threw instead of
// being retried. A render writes the file and indexes it a moment later, so an
// early miss is usually worth one more ask — but only while the backend is up,
// and never forever.
const _imgRetries = new Map()

function retryImageLoad(event, sha256) {
  const el = event?.target
  if (!el || backendStatus.value !== 'ready') return
  const tries = _imgRetries.get(sha256) || 0
  if (tries >= 3) return
  _imgRetries.set(sha256, tries + 1)
  const base = String(el.getAttribute('src') || '').split('?')[0]
  setTimeout(() => { el.src = `${base}?r=${tries + 1}` }, 600 * 2 ** tries)
}

function softRefreshGallery() {
  if ((mainEl.value?.scrollTop ?? 0) < 200) {
    fetchImages(true)
  } else {
    pendingGalleryRefresh.value = true
  }
}

async function fetchDirs() {
  dirsLoading.value = true
  try {
    const res = await fetch('/api/dirs')
    if (res.ok) dirs.value = (await res.json()).dirs || []
  } finally {
    dirsLoading.value = false
  }
}

async function fetchFacets() {
  try {
    const res = await fetch('/api/images/facets')
    if (res.ok) {
      const d = await res.json()
      modelFacets.value = d.models || []
      characterFacets.value = d.characters || []
    }
  } catch { }
}

async function fetchDateRange() {
  dateRangeLoading.value = true
  dateRangeError.value = false
  try {
    const res = await fetch('/api/images/date-range')
    if (!res.ok) throw new Error()
    const d = await res.json()
    if (d.min_mtime && d.max_mtime) {
      dateRangeMin.value = d.min_mtime
      dateRangeMax.value = d.max_mtime
    }
  } catch { dateRangeError.value = true }
  finally { dateRangeLoading.value = false }
}

function isoToMs(iso) { return iso ? new Date(iso).getTime() : 0 }

const sliderDateLabel = computed(() => {
  if (!sliderTimestamp.value) return ''
  return new Date(sliderTimestamp.value).toLocaleDateString(
    locale.value === 'ja' ? 'ja-JP' : 'en-US',
    { year: 'numeric', month: 'short' }
  )
})

const dateSeekActive = computed(() => sliderTimestamp.value !== null)

function onSliderInput(e) {
  sliderTimestamp.value = Number(e.target.value)
  clearTimeout(_dateSeekTimer)
  _dateSeekTimer = setTimeout(() => applyDateSeek(), 300)
}

function onSliderChange(e) {
  sliderTimestamp.value = Number(e.target.value)
  clearTimeout(_dateSeekTimer)
  applyDateSeek()
}

function applyDateSeek() {
  if (!sliderTimestamp.value) return
  if (!['newest', 'oldest'].includes(sortOrder.value)) {
    sortOrder.value = 'newest'
    localStorage.setItem('sortOrder', 'newest')
  }
  fetchImages(true)
}

function clearDateSeek() {
  sliderTimestamp.value = null
  clearTimeout(_dateSeekTimer)
  fetchImages(true)
}

function toggleModel(name) {
  const idx = activeModels.value.indexOf(name)
  activeModels.value = idx === -1
    ? [...activeModels.value, name]
    : activeModels.value.filter(m => m !== name)
  fetchImages(true)
}

// Clicking the girl you are already looking at goes back to everything —
// the same gesture the tag chips use, so there is nothing new to learn.
function toggleCharacter(id) {
  activeCharacter.value = activeCharacter.value === id ? null : id
  fetchImages(true)
}

// The chip has to say the number the click will actually produce, so it
// follows the same toggle the grid does.
function characterCount(c) {
  return showDrafts.value ? c.count : c.visible
}

async function setImageRating(img, n) {
  const newRating = img.star_rating === n ? null : n
  await fetch(`/api/images/${img.sha256}/rating`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rating: newRating }),
  })
  img.star_rating = newRating
  // The detail panel holds the full document fetched for it, not the grid's
  // row: set the row too, or the grid shows the old stars after closing.
  const row = images.value.find(i => i.sha256 === img.sha256)
  if (row) row.star_rating = newRating
  if (selected.value?.sha256 === img.sha256) {
    selected.value = { ...selected.value, star_rating: newRating }
  }
}

function toggleViewMode() {
  if (viewMode.value === 'flat') {
    viewMode.value = 'folder'
    localStorage.setItem('viewMode', 'folder')
    activeDir.value = null
    fetchDirs()
  } else {
    viewMode.value = 'flat'
    localStorage.setItem('viewMode', 'flat')
    activeDir.value = null
    dirs.value = []
    fetchImages(true)
  }
}

function openDir(dir) {
  activeDir.value = dir.path_rel
  fetchImages(true)
}

function closeDir() {
  activeDir.value = null
  images.value = []
  fetchDirs()
}

function goHome() {
  if (viewMode.value === 'folder') {
    activeDir.value = null
    images.value = []
    fetchDirs()
  }
  mainEl.value?.scrollTo({ top: 0, behavior: 'smooth' })
}

async function fetchTags() {
  try {
    const res = await fetch('/api/tags')
    if (!res.ok) return
    tags.value = await res.json()
  } catch { }
}

async function fetchInfo() {
  const res = await fetch('/api/info')
  info.value = await res.json()
}

async function fetchAiStatus() {
  try {
    const res = await fetch('/api/ai/status')
    if (res.ok) aiStatus.value = await res.json()
  } catch { }
}

// ── Backend readiness & coalesced refresh ─────────────────────────────────────
// Background refetches (fetchTags, softRefreshGallery, etc.) fired by
// job_finished are heavy — a single fetchTags scrolls the entire images
// collection through Qdrant. Without coalescing, an AI pipeline that completes
// small batches back-to-back triggers this scroll storm every few seconds.
// We batch into a 1s window and drop calls while the backend is unavailable
// (the ready-transition watch below runs a full resyncAll on recovery, which
// re-reads all filter/sort refs and thus loses no user intent).
const isBackendReady = computed(() => backendStatus.value === 'ready')

let _resyncInFlight = false
async function resyncAll() {
  if (_resyncInFlight) return
  _resyncInFlight = true
  try {
    // Auxiliary data first — these are cheap and don't touch the scroll position.
    const aux = [fetchTags(), fetchFacets(), fetchInfo(), fetchAiStatus(), fetchDateRange()]
    if (viewMode.value === 'folder') {
      await Promise.all([fetchDirs(), ...aux])
    } else {
      // softRefreshGallery respects scroll position: at top it re-fetches, deep
      // in the list it surfaces a manual "reload" button instead of yanking the
      // user back. Fine for recovery paths; on initial mount scrollTop is 0 so
      // the flat gallery refetches immediately.
      softRefreshGallery()
      await Promise.all(aux)
    }
  } finally {
    _resyncInFlight = false
  }
}

let _bgRefreshFlags = null
let _bgRefreshTimer = null
function scheduleBackgroundRefresh(flags) {
  if (!isBackendReady.value) return
  if (!_bgRefreshFlags) _bgRefreshFlags = { tags: false, gallery: false, dateRange: false, aiStatus: false }
  for (const k in flags) if (flags[k]) _bgRefreshFlags[k] = true
  if (_bgRefreshTimer) return
  _bgRefreshTimer = setTimeout(async () => {
    const f = _bgRefreshFlags
    _bgRefreshFlags = null
    _bgRefreshTimer = null
    if (!isBackendReady.value) return
    const tasks = []
    if (f.aiStatus) tasks.push(fetchAiStatus())
    if (f.tags) tasks.push(fetchTags())
    if (f.dateRange) tasks.push(fetchDateRange())
    await Promise.all(tasks)
    if (f.gallery) softRefreshGallery()
  }, 1000)
}

let _waitInFlight = false
async function ensureBackendReadinessMonitor() {
  if (_waitInFlight) return
  _waitInFlight = true
  try {
    await waitForBackend()
  } finally {
    _waitInFlight = false
  }
}

// ── Job stream ────────────────────────────────────────────────────────────────
async function handleJobFinished(job) {
  // GENERATION failure: reset the refine panel before checking for success
  if (job.lane === 'gen' && job.state !== 'succeeded' && refineGenJobId.value === job.id) {
    refineGenJobId.value = null
    refinePhase.value = 'done'
    refineErrorMsg.value = job.error || t('refine.error')
  }

  if (job.state !== 'succeeded') return

  // Scan complete → refresh gallery
  if (SCAN_TITLES.has(job.title)) {
    scheduleBackgroundRefresh({ gallery: true, tags: true, dateRange: true })
  }

  // AI pipeline complete → refresh AI status + gallery
  if (PIPELINE_TITLES.has(job.title)) {
    scheduleBackgroundRefresh({ gallery: true, tags: true, aiStatus: true })
  }

  // GENERATION complete → refresh gallery + notify refine panel
  if (job.lane === 'gen') {
    scheduleBackgroundRefresh({ gallery: true })
    if (refineGenJobId.value === job.id) {
      refineGenJobId.value = null
      refinePhase.value = 'done'
      if (Array.isArray(job.result?.sha256s)) {
        for (const sha256 of job.result.sha256s) {
          if (!comfyGeneratedImages.value.includes(sha256))
            comfyGeneratedImages.value.push(sha256)
        }
      }
    }
  }

  // Daily oracle complete → refresh oracle panel
  if (job.title === 'invoke.daily_oracle') {
    await fetchDailyOracle()
  }

  // EVALUATION complete → update cache for target sha256s and remove from evaluating
  if (job.lane === 'eval') {
    const sha256s = job.meta?.sha256s || []

    // Remove completed job's sha256 entries from the evaluating Map
    if (sha256s.length > 0) {
      const nextEval = new Map(alignmentEvaluating.value)
      for (const sha256 of sha256s) {
        if (nextEval.get(sha256) === job.id) nextEval.delete(sha256)
      }
      alignmentEvaluating.value = nextEval
    }

    // Invalidate cache and re-fetch (targets only; full evaluation clears all).
    // A full evaluation targets the whole loaded list, so the refetch goes
    // through the batch endpoint — one request instead of one per image.
    const targets = sha256s.length > 0 ? sha256s : images.value.map(img => img.sha256)
    for (const sha256 of targets) alignmentCache.value.delete(sha256)

    const targetSet = new Set(targets)
    fetchAlignmentsForImages(images.value.filter(img => targetSet.has(img.sha256)))
  }
}

function startJobStream() {
  if (_jobEventSource) return
  // The cookie carries the token: none in the URL, where logs would keep it.
  const es = new EventSource('/api/jobs/stream')
  _jobEventSource = es

  es.onopen = () => { jobStreamConnected.value = true }

  es.addEventListener('snapshot', (e) => {
    try {
      const data = JSON.parse(e.data)
      const { jobs, resources } = data
      jobsMap.value = new Map(jobs.map(j => [j.id, j]))
      if (resources) resourcesRef.value = resources
      crIngestEvent('snapshot', data)

      // On reconnect: restore alignmentEvaluating from active eval jobs
      const evalMap = new Map()
      for (const job of jobs) {
        if (job.lane === 'eval' && ['queued', 'running', 'cancelling'].includes(job.state)) {
          for (const sha256 of (job.meta?.sha256s || [])) {
            evalMap.set(sha256, job.id)
          }
        }
      }
      if (evalMap.size > 0) alignmentEvaluating.value = evalMap

      // On reload: rejoin a forging run that is still going. The spooler is
      // the one that remembers it — that is what it is for — so nothing about
      // the run is kept on this side.
      if (!refineGroupId.value && !refining.value) {
        const pkg = jobs.find(j =>
          String(j.meta?.group_id || '').startsWith('refine:')
          && REFINE_LIVE_STATES.includes(j.state))
        if (pkg) resumeRefinePackage(pkg.meta.group_id, jobs)
      }
    } catch (err) { console.debug('[sse] snapshot handler failed', err) }
  })

  const upsert = (e) => {
    try {
      const job = JSON.parse(e.data)
      jobsMap.value = pruneJobsMap(new Map(jobsMap.value).set(job.id, job))
      crIngestEvent(e.type, job)
      if (e.type === 'job_finished') {
        _pendingJobUpdates?.delete(job.id)
        handleJobFinished(job)
      }
    } catch (err) { console.debug(`[sse] ${e.type} handler failed`, err) }
  }
  es.addEventListener('job_created', upsert)
  es.addEventListener('job_finished', upsert)

  // **Dismissing a failed job left it on screen (2026-09-21).** The ✕ does reach
  // the server — the spooler drops it from the history and pushes `job_dismissed`
  // — but nothing here listened, and terminal jobs live in `jobsMap` for the whole
  // session, so the row stayed until a reload. Take it out of the map.
  es.addEventListener('job_dismissed', (e) => {
    try {
      const job = JSON.parse(e.data)
      const next = new Map(jobsMap.value)
      next.delete(job.id)
      jobsMap.value = next
      _pendingJobUpdates?.delete(job.id)
      crIngestEvent('job_dismissed', job)
    } catch (err) { console.debug('[sse] job_dismissed handler failed', err) }
  })

  // job_updated is throttled at 250ms (max 4 Hz) to batch reactive updates
  // and reduce Vue full re-render overhead from high-frequency SSE events
  let _pendingJobUpdates = null
  let _pendingJobUpdatesTimer = null
  es.addEventListener('job_updated', (e) => {
    try {
      const job = JSON.parse(e.data)
      crIngestEvent('job_updated', job)
      if (!_pendingJobUpdates) _pendingJobUpdates = new Map()
      _pendingJobUpdates.set(job.id, job)
      if (!_pendingJobUpdatesTimer) {
        _pendingJobUpdatesTimer = setTimeout(() => {
          const newMap = new Map(jobsMap.value)
          for (const [id, j] of _pendingJobUpdates) newMap.set(id, j)
          jobsMap.value = pruneJobsMap(newMap)
          _pendingJobUpdates = null
          _pendingJobUpdatesTimer = null
        }, 250)
      }
    } catch (err) { console.debug('[sse] job_updated handler failed', err) }
  })

  es.addEventListener('resource_stats', (e) => {
    try {
      const data = JSON.parse(e.data)
      if (data.resources) resourcesRef.value = data.resources
      if (data.disks) disksRef.value = data.disks
      if (data.disk_caution_pct != null) diskCautionPct.value = data.disk_caution_pct
      if (data.disk_fault_pct   != null) diskFaultPct.value   = data.disk_fault_pct
      crIngestEvent('resource_stats', data)
    } catch (err) { console.debug('[sse] resource_stats handler failed', err) }
  })

  es.addEventListener('lane_state', (e) => {
    try {
      crIngestEvent('lane_state', JSON.parse(e.data))
    } catch (err) { console.debug('[sse] lane_state handler failed', err) }
  })

  es.onerror = () => {
    jobStreamConnected.value = false
    es.close()
    _jobEventSource = null
    // Drop this connection's pending update batch — the reconnect snapshot
    // supersedes it, and the stale timer would otherwise fire into the new map.
    clearTimeout(_pendingJobUpdatesTimer)
    _pendingJobUpdatesTimer = null
    _pendingJobUpdates = null
    // Treat SSE drop as a backend-availability signal: mark not-ready so
    // scheduleBackgroundRefresh drops incoming refresh requests, and resume
    // /api/health polling so the ready-transition watch fires resyncAll on
    // recovery.
    if (backendStatus.value === 'ready') backendStatus.value = 'connecting'
    ensureBackendReadinessMonitor()
    setTimeout(startJobStream, 3000)
  }
}

function stopJobStream() {
  _jobEventSource?.close()
  _jobEventSource = null
  jobStreamConnected.value = false
}

// ── Scan ──────────────────────────────────────────────────────────────────────
async function triggerScan() {
  await fetch('/api/scan', { method: 'POST' })
}

async function triggerFullScan() {
  await fetch('/api/scan/full', { method: 'POST' })
}

async function triggerRefreshMetadata() {
  await fetch('/api/scan/refresh-metadata', { method: 'POST' })
}

// ── AI Pipeline ───────────────────────────────────────────────────────────────
async function triggerPipeline(sha256s = []) {
  await fetch('/api/ai/pipeline', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sha256s: sha256s.length ? sha256s : [] }),
  })
  showToast(t('toast.pipelineStarted'), 'info')
}

async function cancelPipeline() {
  const job = pipelineState.value
  if (job && job.state !== 'cancelling') await fetch(`/api/jobs/${job.id}/cancel`, { method: 'POST' })
}

async function cancelJob(jobId) {
  await fetch(`/api/jobs/${jobId}/cancel`, { method: 'POST' })
}

async function retryJob(jobId) {
  await fetch(`/api/jobs/${jobId}/retry`, { method: 'POST' })
}

async function retryAllFailed() {
  const failed = [...jobsMap.value.values()].filter(j => j.state === 'failed')
  await Promise.all(failed.map(j => retryJob(j.id)))
}

async function cancelAllQueued() {
  const queued = [...jobsMap.value.values()].filter(j => j.state === 'queued')
  await Promise.all(queued.map(j => cancelJob(j.id)))
}

function formatSize(bytes) {
  if (!bytes) return '—'
  return (bytes / 1024 / 1024).toFixed(2) + ' MB'
}

function formatMtime(iso) {
  if (!iso) return ''
  return iso.replace('T', ' ').substring(0, 19)
}

// ── Tag autocomplete ──────────────────────────────────────────────────────────
async function fetchSuggestions(q) {
  if (!q || q.length < 2) { tagSuggestions.value = []; showSuggestions.value = false; return }
  clearTimeout(suggestTimer)
  suggestTimer = setTimeout(async () => {
    const r = await fetch(`/api/tags/suggest?q=${encodeURIComponent(q)}&limit=8`)
    if (r.ok) {
      tagSuggestions.value = await r.json()
      showSuggestions.value = tagSuggestions.value.length > 0
      suggestionIndex.value = -1
    }
  }, 150)
}

function selectSuggestion(tag) {
  tagsFilter.value[tag] = 'include'
  searchQuery.value = ''
  tagSuggestions.value = []
  showSuggestions.value = false
  fetchImages(true)
}

function onSuggestionKey(e) {
  if (!showSuggestions.value) return
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    suggestionIndex.value = Math.min(suggestionIndex.value + 1, tagSuggestions.value.length - 1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    suggestionIndex.value = Math.max(suggestionIndex.value - 1, -1)
  } else if (e.key === 'Enter' && suggestionIndex.value >= 0) {
    e.preventDefault()
    selectSuggestion(tagSuggestions.value[suggestionIndex.value].tag)
  } else if (e.key === 'Escape') {
    showSuggestions.value = false
  }
}

function hideSuggestionsDelayed() {
  setTimeout(() => { showSuggestions.value = false }, 150)
}

// ── Interaction ───────────────────────────────────────────────────────────────
function onSearchInput() {
  clearTimeout(searchTimer)
  fetchSuggestions(searchQuery.value)
  searchTimer = setTimeout(() => fetchImages(true), 350)
}

const filteredModels = computed(() => {
  const q = tagSearch.value.trim().toLowerCase()
  if (!q) return modelFacets.value
  return modelFacets.value.filter(m => m.model.toLowerCase().includes(q))
})

const availableTagSet = computed(() => {
  if (!Object.keys(tagsFilter.value).length || tagLogic.value !== 'and') return null
  // Model selected: use backend-provided tag universe (model-only filtered, pre-tag-filter)
  if (activeModels.value.length && modelFilteredTagSet.value) {
    return modelFilteredTagSet.value
  }
  // No model: derive from current result set
  const s = new Set()
  for (const img of images.value) {
    for (const t of (img.wd14_tags || [])) s.add(t)
  }
  return s
})

const filteredGroupedTags = computed(() => {
  const q = tagSearch.value.trim().toLowerCase()
  const selectedSet = new Set(Object.keys(tagsFilter.value))
  let list = tags.value

  if (availableTagSet.value) {
    list = list.filter(t => availableTagSet.value.has(t.tag) || selectedSet.has(t.tag))
  }

  if (q) {
    const matched = list.filter(t => t.tag.includes(q))
    return matched.length ? { '': matched } : {}
  }

  const groups = {}
  for (const t of list) {
    const cat = t.category || 'Other'
    if (!groups[cat]) groups[cat] = []
    groups[cat].push(t)
  }
  return groups
})

function selectTag(tag) {
  const cur = tagsFilter.value[tag]
  if (!cur) tagsFilter.value[tag] = 'include'
  else if (cur === 'include') tagsFilter.value[tag] = 'exclude'
  else delete tagsFilter.value[tag]
  showSuggestions.value = false
  fetchImages(true)
}

// The Analyzer's "search this tag" (its colour map and tag network both emit it,
// then close themselves). Sets the tag rather than toggling it: arriving from
// another screen with that tag already on and having it turn *off* is not what
// the click meant.
function searchTag(tag) {
  const name = String(tag || '').trim()
  if (!name) return
  tagsFilter.value = { ...tagsFilter.value, [name]: 'include' }
  showSuggestions.value = false
  fetchImages(true)
}

function clearFilter() {
  searchQuery.value = ''
  tagsFilter.value = {}
  activeModels.value = []
  activeCharacter.value = null
  starFilter.value = null
  videoFilter.value = null
  categoryFilter.value = 'all'
  alignMinFilter.value = null
  showSuggestions.value = false
  if (sortOrder.value === 'relevance') {
    sortOrder.value = 'newest'
    localStorage.setItem('sortOrder', 'newest')
  }
  fetchImages(true)
}


function toggleSearchMode(mode) {
  const prev = searchMode.value
  searchMode.value = mode
  if (mode === 'semantic' && prev !== 'semantic') {
    sortOrder.value = 'relevance'
  } else if (mode !== 'semantic' && prev === 'semantic') {
    sortOrder.value = localStorage.getItem('sortOrder') || 'newest'
  }
  if (effectiveQuery.value) fetchImages(true)
}

function toggleImageSelection(img) {
  const id = img.sha256
  const next = new Set(selectedIds.value)
  next.has(id) ? next.delete(id) : next.add(id)
  selectedIds.value = next
}

// Gallery rows carry only what the grid draws. The detail panel wants the rest
// — prompts, params, raw metadata — so paint the row immediately and fill the
// full document in behind it. The sha guard keeps a slow response from
// overwriting a selection the user has already moved past.
function selectImage(img) {
  if (!img) return
  selected.value = img
  const sha = img.sha256
  fetch(`/api/images/${sha}`)
    .then(r => r.ok ? r.json() : null)
    .then(doc => { if (doc && selected.value?.sha256 === sha) selected.value = doc })
    .catch(() => {})
}

function onImageClick(img) {
  selectImage(img)
}

function onCheckboxClick(e, img) {
  e.stopPropagation()
  const isAdding = !selectedIds.value.has(img.sha256)
  toggleImageSelection(img)
  if (isAdding) flyToBasket(e.currentTarget, img)
}

function removeFromSelection(sha256) {
  const next = new Set(selectedIds.value)
  next.delete(sha256)
  selectedIds.value = next
  if (hoveredThumbnailSha.value === sha256) hoveredThumbnailSha.value = null
}

function clearSelection() {
  selectedIds.value = new Set()
}

function flyToBasket(sourceEl, img) {
  const srcRect = sourceEl.getBoundingClientRect()
  const startX = srcRect.left + srcRect.width / 2 - 20
  const startY = srcRect.top + srcRect.height / 2 - 20
  const destX = 160
  const destY = window.innerHeight - 55

  const el = document.createElement('div')
  el.style.cssText = `position:fixed;left:${startX}px;top:${startY}px;width:40px;height:40px;border-radius:8px;overflow:hidden;pointer-events:none;z-index:9999;box-shadow:0 0 0 2px #a855f7,0 4px 20px rgba(168,85,247,0.5);`
  const imgEl = document.createElement('img')
  imgEl.src = `/api/thumbnails/${img.sha256}.webp`
  imgEl.style.cssText = 'width:100%;height:100%;object-fit:cover;'
  el.appendChild(imgEl)
  document.body.appendChild(el)

  const dx = destX - startX
  const dy = destY - startY
  const midY = Math.min(dy * 0.35, -80)

  el.animate([
    { transform: 'translate(0,0) scale(1)', opacity: 1 },
    { transform: `translate(${dx * 0.3}px,${midY}px) scale(0.85)`, opacity: 0.9, offset: 0.38 },
    { transform: `translate(${dx}px,${dy}px) scale(0.2)`, opacity: 0 },
  ], { duration: 560, easing: 'cubic-bezier(0.4,0,0.2,1)', fill: 'forwards' })
    .finished.then(() => el.remove())
}

const selectedIndex = computed(() => {
  if (!selected.value) return -1
  return images.value.findIndex(img => img.sha256 === selected.value.sha256)
})

function prevImage() {
  if (!lbImgReady.value) return
  const i = selectedIndex.value
  if (i > 0) {
    _markImgPending()
    selectImage(images.value[i - 1])
    if (showLightbox.value) { lbPanX.value = 0; lbPanY.value = 0 }
  }
}

async function nextImage() {
  if (!lbImgReady.value) return
  const i = selectedIndex.value
  if (i < 0) return
  if (i < images.value.length - 1) {
    _markImgPending()
    selectImage(images.value[i + 1])
    if (showLightbox.value) { lbPanX.value = 0; lbPanY.value = 0 }
  } else if (hasMore.value) {
    _markImgPending()
    await fetchImages()
    if (i + 1 < images.value.length) {
      selectImage(images.value[i + 1])
      if (showLightbox.value) {
        lbPanX.value = 0; lbPanY.value = 0
        await nextTick()
        lbContainerRef.value?.focus()
      }
    } else {
      _markImgReady()
    }
  }
}

function clearRefineSession() {
  refinePhase.value = ''
  refinedPrompt.value = ''
  comfyGeneratedImages.value = []
}

async function openRefine() {
  // If running or generating, show panel as-is without resetting
  if (refining.value || refinePhase.value === 'comfy') {
    showRefine.value = true
    return
  }
  showRefine.value = true
  refinePhase.value = ''
  refineStarted.value = false
  thinkText.value = ''
  thinkOpen.value = false
  if (_streamingTimerId) { clearTimeout(_streamingTimerId); _streamingTimerId = null }
  _pendingTokens = ''; _pendingThink = ''; _pendingProgress = null
  streamingText.value = ''
  positivePrompt.value = ''
  negativePromptText.value = ''
  refinedPrompt.value = ''
  removedTags.value = []
  comfyProgress.value = { value: 0, max: 0, node: '' }
  comfyExecuting.value = ''
  comfyGeneratedImages.value = []
  if (workflows.value.length === 0) {
    try {
      const r = await fetch('/api/comfy/workflows')
      if (r.ok) workflows.value = await r.json()
    } catch {}
  }
}

function startNewRefineJob() {
  // Start a new refinement cycle after submitting the job. The previous job continues to be tracked in jobsMap.
  showRefine.value = false
  nextTick(() => {
    refinePhase.value = ''
    refineStarted.value = false
    streamingText.value = ''
    positivePrompt.value = ''
    negativePromptText.value = ''
    refinedPrompt.value = ''
    removedTags.value = []
    refineDirectPrompt.value = null
    comfyGeneratedImages.value = []
    comfyProgress.value = { value: 0, max: 0, node: '' }
    comfyExecuting.value = ''
    refineGenJobId.value = null
    showRefine.value = true
  })
}

function openRefineFromTray() {
  const shas = [...selectedIds.value].slice(0, 6)
  pinnedShas.value = new Set(shas)
  // randomCount = match selection size, at least the number of pins, max 6
  randomCount.value = Math.min(6, Math.max(shas.length, randomCount.value))
  openRefine()
}

function openRefineFromDetail(img) {
  handleSendToRefine({ shas: [img.sha256], text: '' })
}

function openRefineFromHistory(jobId) {
  const job = jobsMap.value.get(jobId)
  if (!job?.meta) return

  const m = job.meta
  const shas = m.sha256s || []

  selectedIds.value = new Set(shas)
  pinnedShas.value  = new Set(shas)
  randomCount.value = Math.min(6, Math.max(shas.length, 1))

  refineInstruction.value          = m.instruction || ''
  refineInstructionMode.value      = m.instruction_mode || 'basic'
  refineStyle.value                = m.prompt_style || 'natural'
  refineMossFormat.value           = m.moss_format || 'caption'
  refineWd14Hints.value            = !!m.wd14_hints
  refineStaging.value              = m.staging || 'move'
  refineProps.value                = m.props_mode || 'keep'
  refineWd14HintMinScore.value     = m.wd14_hint_min_score ?? 0.5
  refineWorkflow.value             = m.workflow_name || ''
  refineBatchCount.value           = m.batch_count  || 1
  refineAutoSubmit.value           = true
  refineDirectPrompt.value         = m.direct_prompt ?? null
  refineDirectNegativePrompt.value = m.direct_negative_prompt || ''
  refineDirectPromptSource.value   = m.direct_prompt ? 'history' : ''

  if (m.weights?.length === shas.length) {
    const wm = new Map()
    shas.forEach((sha, i) => wm.set(sha, Math.round((m.weights[i] ?? 0) * 100)))
    imageWeights.value = wm
  }

  positivePrompt.value     = m.positive_prompt || ''
  negativePromptText.value = m.negative_prompt || ''
  refineStarted.value      = true
  refinePhase.value        = 'done'
  refineGenJobId.value     = null
  comfyGeneratedImages.value = []

  controlRoomVisible.value = false
  showRefine.value         = true
}

// A picture whose check found boxes absent from it: write the script again from
// the same sheet, with those boxes called out by name. The sheet is handed over,
// so the references are never read a second time — a repair costs one text call.
function rerollEmphasising(img) {
  const rec = img?.creation_record || {}
  const sheet = rec.scene_sheet
  const boxes = [...new Set((img?.sheet_check?.missed || []).map(m => m.box))]
  if (!sheet || !boxes.length) return

  const sources = rec.source_images || []
  const shas = sources.map(s => s.sha256).filter(Boolean)
  selectedIds.value = new Set(shas)
  pinnedShas.value = new Set(shas)
  if (sources.length) {
    const wm = new Map()
    sources.forEach(s => wm.set(s.sha256, Math.round((s.weight ?? 0) * 100)))
    imageWeights.value = wm
  }
  refineStyle.value        = rec.prompt_style || 'detailed'
  refineMossFormat.value   = rec.moss_format || 'caption'
  refineWd14Hints.value    = !!rec.wd14_hints
  refineStaging.value      = rec.staging || 'move'
  refineProps.value        = rec.props_mode || 'keep'
  refineInstruction.value  = rec.instruction || ''
  refineWorkflow.value     = rec.workflow_name || ''
  refineBatchCount.value   = rec.batch_count || 1
  refineAutoSubmit.value   = !!rec.workflow_name
  refineDirectPrompt.value = null
  refineSheet.value        = sheet
  refineSheetLocked.value  = []

  _refineSheetRun = { sheet, emphasise: boxes }
  refineSheetMode.value    = 'rewrite'
  controlRoomVisible.value = false
  showRefine.value         = true
  runRefine()
}

async function randomSelect() {
  const pinned = [...pinnedShas.value]
  const slots = Math.max(1, randomCount.value - pinned.length)
  const exclude = [...selectedIds.value].join(',')
  const qs = `n=${slots}${exclude ? `&exclude=${encodeURIComponent(exclude)}` : ''}`
  const res = await fetch(`/api/images/random?${qs}`)
  if (!res.ok) return
  const data = await res.json()
  const newShas = data.images.map(img => img.sha256)
  selectedIds.value = new Set([...pinned, ...newShas])
}

watch(
  () => [...selectedIds.value].slice(0, 6).join(','),
  () => {
    redistributeWeights([...selectedIds.value].slice(0, 6))
  },
  { immediate: true }
)

// Color picker auto-search with debounce
let colorPickTimer = null
watch([colorPickHex, colorPickDistance, colorPickExcludeOpposite], () => {
  clearTimeout(colorPickTimer)
  colorPickTimer = setTimeout(doColorPick, 400)
})

// When randomCount is decreased, remove excess non-pinned images
watch(randomCount, (n) => {
  if (selectedIds.value.size <= n) return
  const pinned = [...pinnedShas.value]
  const loose = [...selectedIds.value].filter(s => !pinnedShas.value.has(s))
  selectedIds.value = new Set([...pinned, ...loose.slice(0, Math.max(0, n - pinned.length))])
})

function togglePin(sha256) {
  const next = new Set(pinnedShas.value)
  if (next.has(sha256)) {
    next.delete(sha256)
    // Unpin: leave selectedIds as-is (remains as a loose selection)
  } else {
    next.add(sha256)
    // Pin: also add to selectedIds (pinned images must always be in the selection)
    if (!selectedIds.value.has(sha256)) {
      selectedIds.value = new Set([...selectedIds.value, sha256])
    }
  }
  pinnedShas.value = next
  if (next.size > randomCount.value) randomCount.value = Math.min(6, next.size)
}

function redistributeWeights(shas) {
  const n = shas.length
  if (n === 0) { imageWeights.value = new Map(); return }
  const next = new Map()
  shas.forEach(sha => next.set(sha, 50))
  imageWeights.value = next
}

function onWeightChange(sha, newValue) {
  const next = new Map(imageWeights.value)
  next.set(sha, newValue)
  imageWeights.value = next
}

const weightTotal = computed(() =>
  [...imageWeights.value.values()].reduce((a, b) => a + b, 0) || 1
)

function normalizedPct(sha) {
  return Math.round(((imageWeights.value.get(sha) ?? 0) / weightTotal.value) * 100)
}

// Which reference the Krea 2 scene sheet takes the person from. The backend
// decides this in scene_sheet.build_mix_plan — exactly one lead, ties going to
// the first — and this mirrors that rule so the screen agrees with the sheet.
// A panel marked "style only" cannot own the person there, so it cannot here.
const leadSha = computed(() => {
  if (!refineKrea.value) return ''
  const shas = [...selectedIds.value].slice(0, 6)
    .filter(s => (imageWeights.value.get(s) ?? 0) > 0)
  if (shas.length < 2) return ''
  const eligible = shas.filter(s => (imageRoles.value.get(s) || 'both') !== 'style')
  const pool = eligible.length ? eligible : shas
  return pool.reduce((best, s) =>
    (imageWeights.value.get(s) ?? 0) > (imageWeights.value.get(best) ?? 0) ? s : best, pool[0])
})

// Cancel has to ask the server now. It used to only abort the local reader and
// rely on the stream cancelling the job on disconnect — but a dropped socket no
// longer stops anything, because that is what made a browser reload lose the
// run. Asking by work package also stops the render, which aborting the reader
// never could once the ComfyUI job was queued.
async function cancelRefine() {
  const group = refineGroupId.value
  if (group) {
    try {
      await fetch(`/api/jobs/groups/${encodeURIComponent(group)}/cancel`, { method: 'POST' })
    } catch (e) {
      console.warn('[refine] cancel request failed', e)
    }
  } else if (refinePromptJobId.value) {
    // No package (an older run): fall back to the single job.
    try {
      await fetch(`/api/jobs/${encodeURIComponent(refinePromptJobId.value)}/cancel`, { method: 'POST' })
    } catch (e) {
      console.warn('[refine] cancel request failed', e)
    }
  }
  refineAbortController?.abort()
}

// Read one refine job's event stream to its end. Used both by a fresh run and
// by rejoining one after a reload — the server keeps the queue, so whatever
// piled up while nobody was listening arrives first, then the live tail.
async function readRefineStream(jobId) {
  refineAbortController = new AbortController()
  const streamRes = await fetch(`/api/ai/refine/${jobId}/stream`, {
    signal: refineAbortController.signal,
  })
  if (!streamRes.ok || !streamRes.body) throw new Error(`Stream HTTP ${streamRes.status}`)

  const reader = streamRes.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() ?? ''
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      try { handleRefineEvent(JSON.parse(line.slice(6))) } catch (err) { console.warn('[refine] stream event failed', err) }
    }
  }
}

// Rejoin a forging run that is still going after a browser reload. Nothing was
// remembered on this side: the spooler's snapshot carries the whole package
// (job meta included), which is what it is for.
const REFINE_LIVE_STATES = ['queued', 'running', 'paused', 'cancelling']

async function resumeRefinePackage(groupId, jobs) {
  const mine = jobs.filter(j => j.meta?.group_id === groupId)
  const promptJob = mine.find(j => j.lane === 'prompt')
  const genJob = mine.find(j => j.lane === 'gen')
  const m = promptJob?.meta || {}

  refineGroupId.value = groupId
  refinePromptJobId.value = promptJob?.id ?? null
  refineGenJobId.value = REFINE_LIVE_STATES.includes(genJob?.state) ? genJob.id : null

  const shas = m.sha256s || []
  if (shas.length) {
    selectedIds.value = new Set(shas)
    pinnedShas.value = new Set(shas)
  }
  if (m.prompt_style) refineStyle.value = m.prompt_style

  refineStarted.value = true
  refineErrorMsg.value = ''
  showRefine.value = true
  controlRoomVisible.value = false

  const promptLive = REFINE_LIVE_STATES.includes(promptJob?.state)
  refinePhase.value = refineGenJobId.value ? 'comfy' : 'llm'
  if (!promptLive) return   // the prose is already written; the render carries on

  refining.value = true
  try {
    await readRefineStream(promptJob.id)
  } catch (e) {
    if (e?.name !== 'AbortError') console.warn('[refine] rejoin failed', e)
  } finally {
    refineAbortController = null
    refining.value = false
    if (refinePhase.value !== 'done' && !refineGenJobId.value) refinePhase.value = 'done'
  }
}

async function runRefine() {
  if (selectedCount.value === 0 && refineDirectPrompt.value === null) return
  refining.value = true
  refineStarted.value = true
  refinePhase.value = 'llm'
  thinkText.value = ''
  thinkOpen.value = false
  if (_streamingTimerId) { clearTimeout(_streamingTimerId); _streamingTimerId = null }
  _pendingTokens = ''; _pendingThink = ''; _pendingProgress = null
  streamingText.value = ''
  positivePrompt.value = ''
  negativePromptText.value = ''
  refinedPrompt.value = ''
  comfyProgress.value = { value: 0, max: 0, node: '' }
  comfyExecuting.value = ''
  comfyGeneratedImages.value = []
  refineErrorMsg.value = ''
  proseMissing.value = false
  refinePromptJobId.value = null
  refineGroupId.value = null
  refinePhaseCode.value = ''
  refineHairTags.value = []
  refineSubjectTags.value = []
  refineClothingTags.value = []
  refineAccessoryTags.value = []
  refinePoseTags.value = []
  refineExpressionTags.value = []
  refineBackgroundTags.value = []
  refineObjectTags.value = []
  refineLightingTags.value = []
  refineInjectedLiterals.value = []
  refineWd14Analysis.value = null
  refineMutationTags.value = []
  refineVariants.value = []
  const sheetRun = _refineSheetRun
  _refineSheetRun = null
  refineSheetChanges.value = []
  if (!sheetRun) {
    // A fresh reading: the old sheet, its versions and its locks belong to
    // another picture.
    refineSheetMode.value = 'read'
    refineSheet.value = null
    refineSheetHistory.value = []
    refineSheetLocked.value = []
    resetDirections()
  }

  try {
    const orderedShas = [...selectedIds.value].slice(0, 6)
    const body = JSON.stringify({
      sha256s: orderedShas,
      weights: orderedShas.map(s => normalizedPct(s) / 100),
      instruction: refineInstruction.value,
      instruction_mode: refineInstructionMode.value,
      temperature: refineTempIsServerDefault.value ? null : refineTemp.value,
      num_ctx: refineNumCtx.value,
      prompt_style: refineStyle.value,
      moss_format: refineMossFormat.value,
      negative_prompt: refineNegative.value,
      suppress_conflict_tags: refineSuppressConflict.value,
      visual_medium: refineKrea.value ? refineVisualMedium.value : '',
      combine_mode: refineCombineMode.value,
      world_mode: refineWorldMode.value,
      wd14_hints: refineKrea.value && refineWd14Hints.value,
      staging: refineKrea.value ? refineStaging.value : 'read',
      props_mode: refineKrea.value ? refineProps.value : 'keep',
      wd14_hint_min_score: refineWd14HintMinScore.value,
      ...(refineKrea.value && sheetRun ? sheetRun : {}),
      wd14_common_ratio: refineCommonRatio.value,
      wd14_unique_count: refineUniqueCount.value,
      divergence: refineDivergence.value,
      variation_count: refineVariationCount.value,
      prose_paragraphs: refineProseParagraphs.value,
      roles: orderedShas.map(s => imageRoles.value.get(s) || 'both'),
      emotion_shift: refineEmotionShift.value,
      auto_submit: refineAutoSubmit.value,
      batch_count: refineBatchCount.value,
      workflow_name: refineWorkflow.value,
      positive_node_id: refinePosNodeId.value,
      negative_node_id: refineNegNodeId.value,
      use_ref_seed: refineUseSeed.value,
      // A run from the sheet is never a direct prompt, even if one is still set.
      ...(refineDirectPrompt.value != null && !sheetRun ? {
        direct_prompt: refineDirectPrompt.value,
        ...(refineDirectNegativePrompt.value ? { direct_negative_prompt: refineDirectNegativePrompt.value } : {}),
      } : {}),
      ...(refineInspireContext.value ? { inspire_context: refineInspireContext.value } : {}),
    })

    // Step 1: Submit job to PROMPT lane → obtain job_id
    const submitRes = await fetch('/api/ai/refine', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body,
    })
    if (!submitRes.ok) throw new Error(`HTTP ${submitRes.status}`)
    const { job_id, group_id } = await submitRes.json()
    refinePromptJobId.value = job_id
    refineGroupId.value = group_id || null

    // Step 2: Connect to token stream
    await readRefineStream(job_id)
  } catch (e) {
    // Without this the panel just flips to 'done' and looks like it succeeded.
    if (e?.name !== 'AbortError') {
      console.error('Refine error:', e)
      refineErrorMsg.value = e?.message || t('refine.error')
    }
  } finally {
    refineAbortController = null
    refining.value = false
    // If refineGenJobId is set, we are waiting for the spooler's ComfyUI job to finish,
    // so do not overwrite with 'done' (handleJobFinished will set it on completion)
    if (refinePhase.value !== 'done' && !refineGenJobId.value) refinePhase.value = 'done'
  }
}

function handleRefineEvent(evt) {
  switch (evt.type) {
    case 'phase':
      refinePhaseCode.value = evt.code || ''
      // A repeating step says which pass it is on ("2 of 6 references").
      refinePhaseN.value = evt.n ?? 0
      refinePhaseTotal.value = evt.total ?? 0
      break
    case 'think':
      for (const line of evt.text.split('\n')) {
        if (_SHEET_CHANGE_RE.test(line.trim())) refineSheetChanges.value.push(line.trim())
      }
      _pendingThink += evt.text
      _scheduleFlush()
      break
    case 'token':
      _pendingTokens += evt.text
      _scheduleFlush()
      break
    case 'done':
      positivePrompt.value = evt.positive || ''
      negativePromptText.value = evt.negative || ''
      refinedPrompt.value = evt.positive || ''
      proseMissing.value = !!evt.prose_missing
      removedTags.value = evt.removed_tags || []
      refineWd14Analysis.value = evt.wd14_analysis || null
      refineMutationTags.value = evt.mutation_tags || []
      refineVariants.value = evt.variants || []
      if (evt.sheet) {
        // Only a sheet the server changed is a version worth undoing to: a
        // rewrite returns the sheet it was given, and pushing it made the next
        // undo land on the same sheet.
        if (refineSheet.value && JSON.stringify(refineSheet.value) !== JSON.stringify(evt.sheet)) {
          refineSheetHistory.value.push(refineSheet.value)
        }
        refineSheet.value = evt.sheet
        refineSheetBaseline.value = JSON.stringify(evt.sheet)
        refineSheetInstruction.value = ''
      }
      refineHairTags.value = evt.hair_tags || []
      refineSubjectTags.value = evt.subject_tags || []
      refineClothingTags.value = evt.clothing_tags || []
      refineAccessoryTags.value = evt.accessory_tags || []
      refinePoseTags.value = evt.pose_tags || []
      refineExpressionTags.value = evt.expression_tags || []
      refineBackgroundTags.value = evt.background_tags || []
      refineObjectTags.value = evt.object_tags || []
      refineLightingTags.value = evt.lighting_tags || []
      refineInjectedLiterals.value = (evt.injected_literals || []).map(
        (x) => (typeof x === 'string' ? x : (x?.text || ''))
      ).filter(Boolean)
      refinePhase.value = evt.auto_submit ? 'comfy' : 'done'
      break
    case 'comfy_queued':
      refinePhase.value = 'comfy'
      break
    case 'comfy_job_id':
      // ComfyUI job via spooler: record job_id and monitor completion via job stream
      refineGenJobId.value = evt.job_id
      refinePhase.value = 'comfy'
      break
    case 'comfy_progress':
      _pendingProgress = { value: evt.value, max: evt.max, node: evt.node || '' }
      _scheduleFlush()
      break
    case 'comfy_executing':
      comfyExecuting.value = evt.node || ''
      break
    case 'comfy_saved':
      if (!comfyGeneratedImages.value.includes(evt.sha256))
        comfyGeneratedImages.value.push(evt.sha256)
      break
    case 'comfy_done':
      refinePhase.value = 'done'
      softRefreshGallery()
      break
    case 'cancelled':
      refinePhase.value = 'done'
      break
    case 'error':
      refinePhase.value = 'done'
      console.error('[Refine SSE error]', evt.message)
      refineErrorMsg.value = evt.message || t('refine.error')
      break
  }
}

function copyToClipboard(text) {
  if (navigator.clipboard) {
    navigator.clipboard.writeText(text)
  } else {
    const el = document.createElement('textarea')
    el.value = text
    el.style.cssText = 'position:fixed;opacity:0'
    document.body.appendChild(el)
    el.select()
    document.execCommand('copy')
    document.body.removeChild(el)
  }
}

// ── Analyzer ──────────────────────────────────────────────────────────────────
const showAnalyzer = ref(false)
// LoRA buckets: the selection goes in, captions come out, a folder is handed over.
const showLora = ref(false)
const loraIncoming = ref([])
function openLoraFromTray() {
  loraIncoming.value = [...selectedIds.value]
  showLora.value = true
}
// LoRA comparison sheet: from the tray (the first selected picture's prompt,
// seed and models) or from a bucket (its trigger and LoRA name).
const showLoraSheet = ref(false)
const loraSheetPrefill = ref(null)
function openLoraSheetFromTray() {
  const sha = [...selectedIds.value][0]
  loraSheetPrefill.value = sha ? { sha256: sha } : null
  showLoraSheet.value = true
}
function openLoraSheetFromBucket(prefill) {
  showLora.value = false
  loraSheetPrefill.value = prefill
  showLoraSheet.value = true
}

// Compare board: the selection side by side, zoomed and panned together
// (the LoRA sheet's board, opened on gallery pictures). The first four.
const COMPARE_MAX = 4
const showCompare = ref(false)
const compareItems = ref([])
function openCompareFromTray() {
  const shas = [...selectedIds.value]
  if (shas.length < 2) return
  if (shas.length > COMPARE_MAX) showToast(t('compare.firstN', { n: COMPARE_MAX }), 'info')
  const names = new Map(images.value.map(img => [img.sha256, img.name]))
  compareItems.value = shas.slice(0, COMPARE_MAX).map(sha => ({ sha256: sha, label: names.get(sha) || sha.slice(0, 12) }))
  showCompare.value = true
}
function removeFromCompare(it) {
  compareItems.value = compareItems.value.filter(x => x.sha256 !== it.sha256)
  if (compareItems.value.length < 1) showCompare.value = false
}

function openAnalyzer() { showAnalyzer.value = true }

// ── Inspire Panel ─────────────────────────────────────────────────────────────
const showInspire = ref(false)
const inspireRunning = ref(false)
const showAbout = ref(false)
const appVersion = __APP_VERSION__

const inspireInitialSlots = computed(() => [...selectedIds.value].slice(0, 6))
const inspireSelectedIds = computed(() => [...selectedIds.value])

const {
  hasSession: inspireHasSession,
  isRunning: inspireIsRunning,
  resetSession: inspireReset,
  // The Refine panel's 「ブレストに戻る」 reads this. The template referred to a
  // bare `brainstormText`, which lives in `InspirePanel`'s setup and is not in
  // scope here — so the button's `v-if` was always false and it never appeared.
  brainstormText,
} = useInspireSession()

const refineHasSession = computed(() =>
  !!refinePhase.value || !!refinedPrompt.value || comfyGeneratedImages.value.length > 0
)
const refineIsRunning = computed(() =>
  refining.value || refinePhase.value === 'llm' || refinePhase.value === 'comfy'
)

function openInspire() { showInspire.value = true }

// ── Invoke Panel ───────────────────────────────────────────────────────────────
const showInvoke = ref(false)

// ── Muse ──────────────────────────────────────────────────────────────────────
// The header button opens **the roster**, not the studio — who to shoot with is
// decided before the studio screen appears. Choosing someone in the roster opens the
// studio (`pickMuseCharacter`).
//
// **Muse Classic retired on 2026-09-12.** There is one studio: Muse.
const showMuse = ref(false)
const showMuseGallery = ref(false)
const museGalleryWorkflow = ref('')
// Whoever the roster chose. Read once on opening (the panel compares it against its
// own session and does nothing if they match).
const musePendingCharacterId = ref('')
// From the chemistry viewer's "shoot these two", the partner arrives as well.
const musePendingPartnerId = ref('')
// A paused shoot. Held so the roster can show "shooting".
const museResume = ref({ available: false, name: '', sessionId: '' })

// ── Video studio ──────────────────────────────────────────────────────────────
// Any still's 🎬 (the gallery detail, a Muse test shot or final) opens the
// studio on that picture. Its own screen: the talk does not live in the shoot.
const showVideoStudio = ref(false)

// Mounted on first open and kept: a screen holds its state (a Muse shoot
// survives being closed) once it exists, as it always did.
function mountOnFirstOpen(isOpen) {
  const mounted = ref(false)
  watch(isOpen, open => { if (open) mounted.value = true }, { immediate: true })
  return mounted
}
const adminMounted = mountOnFirstOpen(showAdmin)
const loraMounted = mountOnFirstOpen(showLora)
const loraSheetMounted = mountOnFirstOpen(showLoraSheet)
const analyzerMounted = mountOnFirstOpen(showAnalyzer)
const inspireMounted = mountOnFirstOpen(showInspire)
const invokeMounted = mountOnFirstOpen(showInvoke)
const museGalleryMounted = mountOnFirstOpen(showMuseGallery)
const museDiaryMounted = mountOnFirstOpen(() => museDiaryModal.value.show)
const museMounted = mountOnFirstOpen(showMuse)
const videoStudioMounted = mountOnFirstOpen(showVideoStudio)
const videoRequest = ref(null)
function makeVideoFrom(sha) {
  if (!sha) return
  selected.value = null
  videoRequest.value = { sha, nonce: Date.now() }
  showVideoStudio.value = true
}

function startDuetPair({ leadId, partnerId }) {
  showMuseGallery.value = false
  musePendingCharacterId.value = leadId
  musePendingPartnerId.value = partnerId
  showMuse.value = true
}

async function openMuse() {
  // Dismiss gallery detail so it cannot cover the panel.
  selected.value = null
  showMuseGallery.value = true
  // `workflows` is otherwise only populated by openRefine()/Admin — Muse used
  // to be reachable without either ever having run, leaving the gallery's and
  // dossier's workflow pickers permanently empty.
  if (workflows.value.length === 0) {
    try {
      const r = await fetch('/api/comfy/workflows')
      if (r.ok) workflows.value = await r.json()
    } catch {}
  }
}

function pickMuseCharacter(id) {
  selected.value = null
  museDossierId.value = ''
  showMuseGallery.value = false
  musePendingCharacterId.value = id
  musePendingPartnerId.value = ''
  // The panel is not removed with v-if — a session survives opening and closing, so
  // toggling `show` does not rebuild it.
  showMuse.value = true
}

function onMuseShow(open) {
  showMuse.value = open
  if (open) {
    selected.value = null
    return
  }
  // If ✕ is pressed by mistake, it lands on the roster (with "shooting" shown)
  // rather than on nothing.
  if (museResume.value.available) showMuseGallery.value = true
}

function onMuseSessionState(state) {
  museResume.value = {
    available: Boolean(state?.available),
    name: String(state?.name || ''),
    sessionId: String(state?.sessionId || ''),
  }
}

function resumeMuseSession() {
  selected.value = null
  showMuseGallery.value = false
  // Clearing the choice sits back down in the paused session as it was.
  musePendingCharacterId.value = ''
  musePendingPartnerId.value = ''
  showMuse.value = true
}

function openImageBySha(sha256) {
  const img = images.value.find(i => i.sha256 === sha256)
  if (img) {
    selectImage(img)
    return
  }
  fetch(`/api/images/${sha256}`)
    .then(r => r.ok ? r.json() : null)
    .then(doc => { if (doc) selected.value = doc })
    .catch(() => {})
}

function handleInvokeSendToRefine(data) {
  // data: { positive_prompt, negative_prompt, sha256, workflow_name }
  const shas = data.sha256 ? [data.sha256] : []
  selectedIds.value = new Set(shas)
  pinnedShas.value = new Set(shas)
  randomCount.value = Math.max(shas.length, 1)
  refineInstruction.value = ''
  refineDirectPrompt.value = data.positive_prompt || ''
  refineDirectNegativePrompt.value = data.negative_prompt || ''
  refineDirectPromptSource.value = 'invoke'
  refineInspireContext.value = null
  refineStyle.value = 'natural'
  if (data.workflow_name) refineWorkflow.value = data.workflow_name
  openRefine()
}

function handleSendToRefine({ shas, text, inspireContext = null }) {
  selectedIds.value = new Set(shas)
  pinnedShas.value = new Set(shas)
  randomCount.value = Math.min(6, Math.max(shas.length, 1))
  refineInstruction.value = text
  refineDirectPrompt.value = null
  refineDirectNegativePrompt.value = ''
  refineDirectPromptSource.value = ''
  refineInspireContext.value = inspireContext
  refineStyle.value = 'natural'
  openRefine()
}

function handleSendToRefineDirect({ shas, directPrompt, directNegativePrompt = '', source = '', inspireContext = null, workflow_name = '' }) {
  selectedIds.value = new Set(shas)
  pinnedShas.value = new Set(shas)
  randomCount.value = Math.min(6, Math.max(shas.length || 1, 1))
  refineInstruction.value = ''
  refineDirectPrompt.value = directPrompt
  refineDirectNegativePrompt.value = directNegativePrompt
  refineDirectPromptSource.value = source
  refineInspireContext.value = inspireContext
  refineStyle.value = 'natural'
  if (workflow_name) refineWorkflow.value = workflow_name
  openRefine()
}

function handleToggleImageSelection(img, sourceEl) {
  const s = new Set(selectedIds.value)
  const isAdding = !s.has(img.sha256)
  if (isAdding) {
    s.add(img.sha256)
    if (sourceEl) flyToBasket(sourceEl, img)
  } else {
    s.delete(img.sha256)
  }
  selectedIds.value = s
}

// ── Lifecycle ─────────────────────────────────────────────────────────────────
onMounted(async () => {
  // Set up the observer before anything async — waitForBackend/fetchImages can
  // hang for up to 30s and the observer must be live for scrolls during that time.
  observer = new IntersectionObserver(entries => {
    sentinelVisible.value = entries[0].isIntersecting
    maybeFetchNext()
  }, { root: mainEl.value, rootMargin: '200px' })
  if (sentinel.value) {
    observer.observe(sentinel.value)
  }
  // The sentinel lives in the flat-view v-else branch, so it unmounts on view
  // switches (and is absent when starting in folder view) — re-observe on remount.
  watch(sentinel, (el, old) => {
    if (old) { observer.unobserve(old); sentinelVisible.value = false }
    if (el) observer.observe(el)
  })

  await waitForBackend()

  startJobStream()
  runStartupChecks()

  await resyncAll()

  // Watch for backend ready-transitions AFTER the initial sync so the initial
  // load isn't delayed by the 2s flap guard. Subsequent transitions (server
  // restart recovery) go through this path and re-sync once things stabilize.
  watch(backendStatus, async (s, prev) => {
    if (prev === 'ready' || s !== 'ready') return
    await new Promise(r => setTimeout(r, 2000))
    if (backendStatus.value !== 'ready') return
    await resyncAll()
  })
})

function onVisibilityChange() {
  if (document.hidden) {
    if (_graphSim) _graphSim.stop()
  } else {
    if (_graphSim && _graphSim.alpha() > _graphSim.alphaMin()) _graphSim.restart()
    nextTick(() => window.dispatchEvent(new Event('resize')))
  }
}

// Close graph context menu on any document click (v-click-outside alternative)
function _onDocClick() { if (graphContextMenu.value) graphContextMenu.value = null }

function _onGlobalKey(e) {
  const tag = e.target?.tagName
  const inInput = tag === 'INPUT' || tag === 'TEXTAREA' || e.target?.isContentEditable
  if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && !inInput) {
    e.preventDefault()
    controlRoomVisible.value = !controlRoomVisible.value
    return
  }
  if (e.key === 'Escape') {
    // Gallery image detail sits above the panels; close it before they handle Esc.
    if (showLightbox.value) {
      closeLightbox()
      e.preventDefault()
      e.stopPropagation()
      return
    }
    if (selected.value) {
      selected.value = null
      e.preventDefault()
      e.stopPropagation()
      return
    }
    if (controlRoomVisible.value) {
      controlRoomVisible.value = false
    }
  }
}

// ── API token prompt ─────────────────────────────────────────────────────────
const showTokenPrompt = ref(false)
const tokenInput = ref('')

function openTokenPrompt() {
  tokenInput.value = sessionStorage.getItem('api_token') ?? ''
  showTokenPrompt.value = true
}

function saveToken() {
  const t = tokenInput.value.trim()
  if (!t) return
  saveAndSyncToken(t)
  showTokenPrompt.value = false
  window.location.reload()
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  document.addEventListener('click', _onDocClick)
  document.addEventListener('keydown', _onGlobalKey)
  window.addEventListener('api-unauthorized', openTokenPrompt)
})

onUnmounted(() => {
  observer?.disconnect()
  stopJobStream()
  clearTimeout(searchTimer)
  clearTimeout(_dateSeekTimer)
  document.removeEventListener('visibilitychange', onVisibilityChange)
  document.removeEventListener('click', _onDocClick)
  document.removeEventListener('keydown', _onGlobalKey)
  window.removeEventListener('api-unauthorized', openTokenPrompt)
})
</script>

<template>
  <div class="h-screen bg-gray-950 text-gray-100 flex flex-col">

    <!-- ── Control Room Status Bar ── -->
    <div
      class="cr-statusline"
      :class="`cr-statusline--${masterStatus.toLowerCase()}`"
      @click="controlRoomVisible = true"
      title="Control Room (/)"
    />

    <!-- ── Header ── -->
    <header class="sticky top-0 z-[var(--z-header)] bg-gray-900 border-b border-gray-800">
      <div class="flex items-center gap-2 px-4 py-2.5 flex-wrap">
        <button @click="goHome" class="flex items-center gap-2 cursor-pointer focus:outline-none">
          <img src="/logo.png" alt="Ranbell Image" class="h-7 w-7 rounded-md flex-shrink-0" />
          <h1 class="text-base font-bold text-purple-400 tracking-tight whitespace-nowrap">Ranbell Image</h1>
        </button>
        <span class="text-gray-600 text-xs whitespace-nowrap">
          <template v-if="viewMode === 'folder' && activeDir === null">{{ $t('header.folderCount', { n: dirs.length }) }}</template>
          <template v-else-if="viewMode === 'folder'">{{ $t('header.imageCount', { n: images.length.toLocaleString() }) }}</template>
          <template v-else>{{ $t('header.imageCount', { n: total.toLocaleString() }) }}</template>
        </span>

        <!-- Search mode toggle (flat only) -->
        <template v-if="viewMode === 'flat'">
        <div class="flex rounded-lg overflow-hidden border border-gray-700 text-xs">
          <button @click="toggleSearchMode('keyword')"
            :class="searchMode==='keyword' ? 'bg-gray-600 text-white' : 'bg-gray-800 text-gray-400 hover:bg-gray-700'"
            class="px-2.5 py-1.5 transition-colors">{{ $t('header.search.keyword') }}</button>
          <button @click="toggleSearchMode('semantic')"
            :class="searchMode==='semantic' ? 'bg-purple-600 text-white' : 'bg-gray-800 text-gray-400 hover:bg-gray-700'"
            class="px-2.5 py-1.5 border-l border-gray-700 transition-colors"
            :title="aiStatus?.vector_count ? $t('header.search.semanticTitle', { count: aiStatus.vector_count }) : $t('header.search.semanticTitleEmpty')">
            {{ $t('header.search.semantic') }}
          </button>
        </div>

        <!-- Search input -->
        <div class="relative flex-1 min-w-40">
          <input v-model="searchQuery" @input="onSearchInput" @keydown="onSuggestionKey"
            @focus="fetchSuggestions(searchQuery)" @blur="hideSuggestionsDelayed"
            type="text"
            :placeholder="searchMode==='semantic' ? $t('header.search.placeholderSemantic') : $t('header.search.placeholderKeyword')"
            class="w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-1.5 text-sm placeholder-gray-500 focus:outline-none focus:border-purple-500 transition-colors" />
          <button v-if="searchQuery" @click="clearFilter"
            class="absolute right-2 top-1/2 -translate-y-1/2 text-gray-500 hover:text-gray-300 text-xs">✕</button>

          <!-- Tag autocomplete dropdown -->
          <div v-if="showSuggestions && tagSuggestions.length"
            class="absolute top-full left-0 right-0 mt-1 bg-gray-800 border border-gray-700 rounded-lg shadow-xl z-[var(--z-popover)] overflow-hidden">
            <div v-for="(s, i) in tagSuggestions" :key="s.tag"
              @mousedown.prevent="selectSuggestion(s.tag)"
              :class="i === suggestionIndex ? 'bg-purple-700/60 text-white' : 'hover:bg-gray-700 text-gray-200'"
              class="flex items-center justify-between px-3 py-2 cursor-pointer text-sm transition-colors">
              <span>{{ s.tag }}</span>
              <span class="text-xs text-gray-500 ml-2">{{ s.count }}</span>
            </div>
          </div>
        </div>

        <!-- Sort -->
        <select :value="sortOrder" @change="setSort($event.target.value)"
          class="text-xs bg-gray-800 border border-gray-700 rounded-lg px-2 py-1.5 text-gray-300 cursor-pointer focus:outline-none focus:border-purple-500 transition-colors">
          <option v-if="(searchMode === 'semantic' && searchQuery) || Object.values(tagsFilter).some(v => v === 'include')" value="relevance">{{ $t('header.sort.relevance') }}</option>
          <option v-for="opt in SORT_OPTIONS" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
        </select>
        </template><!-- /flat-only search UI -->

        <!-- Active jobs summary → opens Control Room -->
        <button v-if="headerActiveJobs.length > 0"
          @click="controlRoomVisible = true"
          class="flex items-center gap-1.5 text-xs text-gray-400 hover:text-gray-200 whitespace-nowrap transition-colors min-w-0 max-w-[40vw]">
          <span class="w-1.5 h-1.5 rounded-full inline-block flex-shrink-0"
            :class="headerActiveJobs[0].state === 'running' ? 'bg-blue-400 animate-pulse' : headerActiveJobs[0].state === 'cancelling' ? 'bg-orange-400 animate-pulse' : 'bg-yellow-400'"></span>
          <span class="truncate" :title="headerActiveJobs[0].title">{{ jobLabel(headerActiveJobs[0].title, { t, te }) }}</span>
          <span v-if="headerActiveJobs[0].state === 'running' && jobProgress(headerActiveJobs[0], { t, te })" class="text-gray-500 truncate">{{ jobProgress(headerActiveJobs[0], { t, te }) }}</span>
          <span v-else-if="headerActiveJobs[0].state === 'running' && headerActiveJobs[0].progress > 0" class="text-gray-500">{{ Math.round(headerActiveJobs[0].progress * 100) }}%</span>
          <span v-else-if="headerActiveJobs[0].state === 'queued'" class="text-yellow-400/70">{{ $t('header.jobQueued') }}</span>
          <span v-else-if="headerActiveJobs[0].state === 'cancelling'" class="text-orange-400/70">{{ $t('header.jobCancelling') }}</span>
          <span v-if="headerActiveJobs.length > 1" class="text-gray-500 flex-shrink-0">{{ $t('header.jobMore', { n: headerActiveJobs.length - 1 }) }}</span>
        </button>

        <!-- Action buttons -->
        <div class="flex items-center gap-1.5 ml-auto">
          <!-- Color picker toggle -->
          <button @click="colorPickerVisible = !colorPickerVisible"
            :title="$t('colorPick.label')"
            :class="colorPickerVisible || colorPickActive ? 'text-rose-400 border-rose-700/60 bg-rose-900/30' : 'text-gray-400 border-gray-700'"
            class="px-2 py-1.5 bg-gray-800 hover:bg-gray-700 rounded-lg text-sm transition-colors border">
            <span class="relative">
              🎨
              <span v-if="colorPickActive && !colorPickerVisible"
                class="absolute -top-0.5 -right-0.5 w-1.5 h-1.5 bg-rose-500 rounded-full"></span>
            </span>
          </button>
          <!-- Language toggle -->
          <button @click="toggleLocale" :title="locale === 'ja' ? 'Switch to English' : 'Switch to Japanese'"
            class="px-2 py-1.5 bg-gray-800 hover:bg-gray-700 rounded-lg text-xs text-gray-400 transition-colors border border-gray-700 font-medium tracking-wide">
            {{ locale === 'ja' ? 'EN' : 'JA' }}
          </button>
          <!-- View mode toggle -->
          <button @click="toggleViewMode"
            :title="viewMode === 'folder' ? $t('header.viewFlat') : $t('header.viewFolder')"
            :class="viewMode === 'folder' ? 'text-yellow-400 border-yellow-700/50 bg-yellow-900/20' : 'text-gray-400 border-gray-700'"
            class="px-2 py-1.5 bg-gray-800 hover:bg-gray-700 rounded-lg text-sm transition-colors border">
            {{ viewMode === 'folder' ? '📂' : '🗂️' }}
          </button>
          <!-- System status lamp — synced with masterStatus in Control Room -->
          <span class="flex items-center p-1.5 rounded-lg bg-gray-800/60 border border-gray-700/50 cursor-pointer select-none"
            :title="`System: ${masterStatus}`"
            @click="controlRoomVisible = true">
            <span class="w-2 h-2 rounded-full inline-block transition-colors"
              :class="{
                'bg-red-500':                  masterStatus === 'FAULT',
                'bg-yellow-500 animate-pulse':  masterStatus === 'CAUTION',
                'bg-green-500 animate-pulse':   masterStatus === 'NOMINAL' && hasAnyActiveJob,
                'bg-green-700':                 masterStatus === 'NOMINAL' && !hasAnyActiveJob,
              }" />
          </span>

          <button @click="showAbout = true"
            class="px-2 py-1.5 bg-gray-800 hover:bg-gray-700 rounded-lg text-xs transition-colors" title="About">
            <img src="/logo.png" alt="About" class="h-4 w-4 rounded" />
          </button>
          <button @click="openAnalyzer"
            class="px-2.5 py-1.5 bg-gray-800 hover:bg-gray-700 rounded-lg text-xs transition-colors">{{ $t('analyzer.open') }}</button>
          <button @click="openAdmin"
            class="px-2.5 py-1.5 bg-gray-800 hover:bg-gray-700 rounded-lg text-xs transition-colors">{{ $t('header.admin') }}</button>
          <button @click="showInvoke = true"
            class="px-3 py-1.5 bg-violet-900/70 hover:bg-violet-800/80 border border-violet-600/40 hover:border-violet-500/60 rounded-lg text-xs font-medium text-violet-200 transition-colors whitespace-nowrap">
            {{ $t('header.invoke') }}
          </button>
          <button @click="openMuse()"
            :title="$t('header.museTitle')"
            class="px-3 py-1.5 bg-cyan-900/70 hover:bg-cyan-800/80 border border-cyan-600/40 hover:border-cyan-500/60 rounded-lg text-xs font-medium text-cyan-200 transition-colors whitespace-nowrap">
            {{ $t('header.muse') }}
          </button>
          <button @click="triggerScan" :disabled="scanState?.state === 'running'"
            class="px-3 py-1.5 bg-purple-600 hover:bg-purple-500 disabled:opacity-40 rounded-lg text-xs font-medium transition-colors whitespace-nowrap">
            {{ scanState?.state === 'running' ? $t('header.scan.running') : $t('header.scan.button') }}
          </button>
        </div>
      </div>

      <!-- Quality bar (flat mode only) -->
      <template v-if="viewMode === 'flat'">
      <div class="flex items-center gap-x-4 gap-y-1 px-4 py-1.5 border-t border-gray-800/50 flex-wrap text-xs">
        <!-- Category filter -->
        <div class="flex items-center gap-1.5 flex-shrink-0">
          <span class="text-gray-500 mr-0.5">{{ $t('header.filter.category') }}:</span>
          <button @click="categoryFilter = 'all'; fetchImages(true)"
            :class="categoryFilter === 'all' ? 'bg-gray-600 text-white border-gray-500' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
            class="px-2 py-0.5 rounded-full border transition-colors">{{ $t('header.filter.categoryAll') }}</button>
          <button @click="categoryFilter = categoryFilter === 'AI' ? 'all' : 'AI'; fetchImages(true)"
            :class="categoryFilter === 'AI' ? 'bg-purple-700 text-white border-purple-500' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
            class="px-2 py-0.5 rounded-full border transition-colors">{{ $t('header.filter.categoryAI') }}</button>
          <button @click="categoryFilter = categoryFilter === 'NR' ? 'all' : 'NR'; fetchImages(true)"
            :class="categoryFilter === 'NR' ? 'bg-amber-700 text-white border-amber-500' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
            class="px-2 py-0.5 rounded-full border transition-colors">{{ $t('header.filter.categoryNR') }}</button>
        </div>

        <div class="w-px h-3 bg-gray-700 flex-shrink-0"></div>

        <!-- Muse board sketches -->
        <button @click="showDrafts = !showDrafts; fetchImages(true)"
          :title="$t('gallery.showDraftsHint')"
          :class="showDrafts ? 'bg-teal-800 text-teal-100 border-teal-600' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
          class="px-2 py-0.5 rounded-full border transition-colors flex-shrink-0">{{ $t('gallery.showDrafts') }}</button>

        <div class="w-px h-3 bg-gray-700 flex-shrink-0"></div>

        <!-- Star rating filter -->
        <div class="flex items-center gap-1 flex-shrink-0">
          <span class="text-gray-500 mr-0.5">★:</span>
          <button v-for="n in 5" :key="n"
            @click="starFilter = starFilter === n ? null : n; fetchImages(true)"
            class="px-1.5 py-0.5 rounded transition-colors leading-none"
            :class="starFilter === n ? 'text-yellow-400 bg-yellow-400/10 border border-yellow-600/50' : 'text-gray-600 hover:text-yellow-400/60 border border-transparent'">★{{ n }}+</button>
          <button v-if="starFilter" @click="starFilter = null; fetchImages(true)"
            class="text-gray-500 hover:text-gray-300 ml-0.5 leading-none">✕</button>
        </div>

        <div class="w-px h-3 bg-gray-700 flex-shrink-0"></div>

        <!-- Made into a video in the studio -->
        <div class="flex items-center gap-1 flex-shrink-0">
          <span class="text-gray-500 mr-0.5">🎬:</span>
          <button v-for="v in ['talk', 'prompt']" :key="v"
            @click="videoFilter = videoFilter === v ? null : v; fetchImages(true)"
            :title="$t(`header.filter.video_${v}Hint`)"
            :class="videoFilter === v ? 'bg-emerald-800 text-emerald-100 border-emerald-600' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
            class="px-2 py-0.5 rounded-full border transition-colors">{{ $t(`header.filter.video_${v}`) }}</button>
        </div>

        <div class="w-px h-3 bg-gray-700 flex-shrink-0"></div>

        <!-- Alignment score filter -->
        <div class="flex items-center gap-1 flex-shrink-0">
          <span class="text-gray-500 mr-0.5">{{ $t('header.filter.alignMin') }}:</span>
          <button @click="alignMinFilter = null; fetchImages(true)"
            :class="alignMinFilter === null ? 'bg-gray-600 text-white border-gray-500' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
            class="px-2 py-0.5 rounded-full border transition-colors">{{ $t('header.filter.alignOff') }}</button>
          <button v-for="pct in [60, 70, 80]" :key="pct"
            @click="alignMinFilter = alignMinFilter === pct/100 ? null : pct/100; fetchImages(true)"
            :class="alignMinFilter === pct/100 ? 'bg-orange-700 text-white border-orange-500' : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border-gray-700'"
            class="px-2 py-0.5 rounded-full border transition-colors">≥{{ pct }}%</button>
        </div>

        <!-- Date timeline slider -->
        <template v-if="dateRangeMin && dateRangeMax && isoToMs(dateRangeMax) > isoToMs(dateRangeMin)">
          <div class="w-px h-3 bg-gray-700 flex-shrink-0"></div>
          <div class="flex items-center gap-2 flex-shrink-0 ml-auto">
            <span class="text-gray-500">{{ $t('header.filter.dateSeek') }}</span>
            <span v-if="dateSeekActive" class="flex items-center gap-1 text-violet-300">
              <span class="w-1.5 h-1.5 rounded-full bg-violet-400 flex-shrink-0"></span>
              {{ sliderDateLabel }}
              <button @click="clearDateSeek" class="text-gray-500 hover:text-gray-300 ml-0.5 leading-none">✕</button>
            </span>
            <input type="range"
              :min="isoToMs(dateRangeMin)"
              :max="isoToMs(dateRangeMax)"
              :value="sliderTimestamp ?? isoToMs(dateRangeMax)"
              :disabled="dateRangeLoading"
              @input="onSliderInput"
              @change="onSliderChange"
              class="w-32 h-1.5 appearance-none rounded-full cursor-pointer bg-gray-700 accent-violet-500 disabled:opacity-40 disabled:cursor-not-allowed" />
            <span class="text-gray-600 text-[10px] whitespace-nowrap">
              {{ new Date(dateRangeMin).getFullYear() }}–{{ new Date(dateRangeMax).getFullYear() }}
            </span>
          </div>
        </template>
        <div v-else-if="dateRangeError" class="flex items-center gap-1 ml-auto flex-shrink-0">
          <span class="text-gray-600 text-[10px]">{{ $t('header.filter.dateSeekError') }}</span>
          <button @click="fetchDateRange" class="text-gray-500 hover:text-gray-300 text-[10px] underline">
            {{ $t('header.filter.dateSeekRetry') }}
          </button>
        </div>
      </div>
      </template><!-- /flat-only quality bar -->

      <!-- Similar / Color-pick banner -->
      <div v-if="similarSource" class="flex items-center gap-2 px-4 py-1.5 border-t"
        :class="similarSource._colorPickMode ? 'bg-rose-950/60 border-rose-800/40'
              : similarSource._colorMode     ? 'bg-pink-950/60 border-pink-800/40'
              :                                'bg-indigo-950/60 border-indigo-800/40'">
        <!-- Color swatch for colorPickMode; thumbnail otherwise -->
        <div v-if="similarSource._colorPickMode"
          :style="`background:${similarSource._hex}`"
          class="h-6 w-6 rounded border border-rose-700/50 flex-shrink-0" />
        <div v-else class="flex-shrink-0"
          @mouseenter="similarThumbHover = true" @mouseleave="similarThumbHover = false">
          <img :src="`/api/thumbnails/${similarSource.sha256}.webp`"
            class="h-6 w-6 rounded object-cover cursor-pointer"
            :class="similarSource._colorMode ? 'border border-pink-700/50' : 'border border-indigo-700/50'" />
          <Teleport to="body">
            <div v-if="similarThumbHover"
              class="fixed top-16 left-4 z-[var(--z-dragghost)] pointer-events-none">
              <img :src="`/api/thumbnails/${similarSource.sha256}.webp`"
                class="w-48 h-auto max-h-72 rounded-xl object-contain bg-gray-900 shadow-2xl ring-1"
                :class="similarSource._colorMode ? 'ring-pink-600/50' : 'ring-indigo-600/50'" />
            </div>
          </Teleport>
        </div>
        <span class="text-xs"
          :class="similarSource._colorPickMode ? 'text-rose-300'
                : similarSource._colorMode     ? 'text-pink-300'
                :                                'text-indigo-300'">
          {{ similarSource._colorPickMode ? $t('colorPick.resultLabel', { hex: similarSource._hex })
           : similarSource._colorMode     ? $t('header.similar.color')
           :                                $t('header.similar.semantic') }}
        </span>
        <span v-if="!similarSource._colorPickMode" class="text-xs truncate max-w-[200px]"
          :class="similarSource._colorMode ? 'text-pink-200' : 'text-indigo-200'">{{ similarSource.name }}</span>
        <span class="text-xs"
          :class="similarSource._colorPickMode ? 'text-rose-500'
                : similarSource._colorMode     ? 'text-pink-500'
                :                                'text-indigo-500'">{{ $t('header.similar.count', { n: images.length }) }}</span>
        <button @click="clearSimilar"
          class="ml-auto text-xs px-2 py-0.5 rounded transition-colors"
          :class="similarSource._colorPickMode ? 'text-rose-400 hover:text-white bg-rose-800/50 hover:bg-rose-700/70'
                : similarSource._colorMode     ? 'text-pink-400 hover:text-white bg-pink-800/50 hover:bg-pink-700/70'
                :                                'text-indigo-400 hover:text-white bg-indigo-800/50 hover:bg-indigo-700/70'">
          {{ $t('header.similar.clear') }}
        </button>
      </div>

      <!-- Color picker bar (toggle) -->
      <div v-if="colorPickerVisible" class="flex items-center gap-3 px-4 py-1.5 border-t border-gray-800/40">
        <!-- Color swatch + hidden input -->
        <label class="flex items-center gap-1.5 cursor-pointer flex-shrink-0" :title="$t('colorPick.label')">
          <div :style="`background:${colorPickHex}`"
            :class="colorPickActive ? 'ring-2 ring-rose-500' : 'ring-1 ring-gray-600'"
            class="w-5 h-5 rounded flex-shrink-0 transition-shadow" />
          <input type="color" v-model="colorPickHex" class="sr-only" />
          <span class="text-xs text-gray-500">{{ $t('colorPick.label') }}</span>
        </label>

        <!-- Similarity slider -->
        <div class="flex items-center gap-1.5 flex-shrink-0">
          <span class="text-xs text-gray-600">{{ $t('colorPick.narrow') }}</span>
          <input type="range" v-model.number="colorPickDistance" min="5" max="60" step="1"
            class="w-28 accent-rose-500" />
          <span class="text-xs text-gray-600">{{ $t('colorPick.wide') }}</span>
        </div>

        <!-- Exclude opposite hues -->
        <label class="flex items-center gap-1 text-xs text-gray-500 cursor-pointer select-none flex-shrink-0">
          <input type="checkbox" v-model="colorPickExcludeOpposite" class="accent-rose-500 rounded" />
          {{ $t('colorPick.excludeOpposite') }}
        </label>

        <!-- Right side: loading spinner + clear button -->
        <div class="ml-auto flex items-center gap-2 flex-shrink-0">
          <svg v-if="colorPickLoading" class="w-3 h-3 text-rose-400 animate-spin" fill="none" viewBox="0 0 24 24">
            <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
            <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
          </svg>
          <button v-if="colorPickActive" @click="clearSimilar"
            class="text-xs text-rose-400 hover:text-white px-1.5 py-0.5 rounded bg-rose-900/50 hover:bg-rose-800/70 transition-colors">
            ✕
          </button>
        </div>
      </div>

      <!-- Active filter bar -->
      <div v-if="Object.keys(tagsFilter).length || searchQuery || activeModels.length || alignMinFilter !== null || activeCharacter"
        class="flex items-center gap-1.5 px-4 pt-1 pb-1 flex-wrap">
        <span class="text-xs text-gray-500 mr-0.5">{{ $t('header.filter.label') }}</span>

        <!-- who is in the picture -->
        <span v-if="activeCharacter"
          class="flex items-center gap-1 px-2 py-0.5 bg-sky-900/60 border border-sky-600/50 rounded-full text-xs text-sky-200">
          🎬 {{ (characterFacets.find(c => c.character_id === activeCharacter) || {}).name || activeCharacter.slice(0, 8) }}
          <button @click="toggleCharacter(activeCharacter)" class="text-sky-400 hover:text-white leading-none">✕</button>
        </span>

        <!-- keyword badge -->
        <span v-if="searchQuery"
          class="flex items-center gap-1 px-2 py-0.5 bg-gray-700 border border-gray-600 rounded-full text-xs text-gray-200">
          🔍 "{{ searchQuery }}"
          <button @click="searchQuery = ''; fetchImages(true)" class="text-gray-400 hover:text-white leading-none">✕</button>
        </span>

        <!-- AND/OR toggle (visible when 2+ include tags) -->
        <div v-if="Object.values(tagsFilter).filter(v => v === 'include').length >= 2"
          class="flex rounded-md overflow-hidden border border-gray-700 text-xs mr-0.5">
          <button @click="tagLogic = 'and'; fetchImages(true)"
            :class="tagLogic === 'and' ? 'bg-purple-700 text-white' : 'bg-gray-800 text-gray-400 hover:bg-gray-700'"
            class="px-2 py-0.5 transition-colors">AND</button>
          <button @click="tagLogic = 'or'; fetchImages(true)"
            :class="tagLogic === 'or' ? 'bg-purple-700 text-white' : 'bg-gray-800 text-gray-400 hover:bg-gray-700'"
            class="px-2 py-0.5 border-l border-gray-700 transition-colors">OR</button>
        </div>

        <!-- tag badges (include=blue, exclude=red) -->
        <span v-for="[tag, state] in Object.entries(tagsFilter)" :key="'tag-' + tag"
          class="flex items-center gap-1 px-2 py-0.5 rounded-full text-xs cursor-pointer select-none transition-colors"
          :class="state === 'exclude'
            ? 'bg-red-900/60 border border-red-600/50 text-red-200'
            : 'bg-blue-800/60 border border-blue-600/50 text-blue-200'"
          @click="selectTag(tag)"
          :title="state === 'exclude' ? $t('header.filter.tagExclude') : $t('header.filter.tagInclude')">
          <span v-if="state === 'exclude'" class="opacity-70">🚫</span>
          <span :class="state === 'exclude' ? 'line-through opacity-70' : ''">{{ tag }}</span>
          <button @click.stop="delete tagsFilter[tag]; fetchImages(true)" class="opacity-50 hover:opacity-100 leading-none ml-0.5">✕</button>
        </span>

        <!-- model badges -->
        <span v-for="m in activeModels" :key="m"
          class="flex items-center gap-1 px-2 py-0.5 bg-amber-800/60 border border-amber-600/50 rounded-full text-xs text-amber-200">
          🤖 {{ m.replace(/\.(safetensors|ckpt|pt)$/i, '') }}
          <button @click="toggleModel(m)" class="text-amber-400 hover:text-white leading-none">✕</button>
        </span>

        <!-- align_min badge -->
        <span v-if="alignMinFilter !== null"
          class="flex items-center gap-1 px-2 py-0.5 bg-orange-800/60 border border-orange-600/50 rounded-full text-xs text-orange-200">
          {{ $t('header.filter.alignBadge', { pct: Math.round(alignMinFilter * 100) }) }}
          <button @click="alignMinFilter = null; fetchImages(true)" class="text-orange-300 hover:text-white leading-none">✕</button>
        </span>

        <span v-if="searchMode === 'semantic' && searchQuery"
          class="text-xs text-purple-400 bg-purple-900/30 px-1.5 py-0.5 rounded">semantic</span>
      </div>


      <!-- Tag bar -->
      <div v-if="tags.length" class="px-4 pb-2">
        <!-- Always-visible row: search + All + toggle -->
        <div class="flex items-center gap-2">
          <button @click="clearFilter"
            :class="Object.keys(tagsFilter).length === 0 && !searchQuery && !activeModels.length ? 'bg-purple-600 text-white' : 'bg-gray-800 text-gray-400 hover:bg-gray-700'"
            class="flex-shrink-0 px-3 py-1 rounded-full text-xs transition-colors">{{ $t('header.filter.all') }}</button>
          <div class="relative flex-1">
            <input v-model="tagSearch" type="text" :placeholder="$t('header.filter.tagSearch')"
              @focus="tagsExpanded = true"
              class="w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-1.5 text-xs text-gray-300 placeholder-gray-600 focus:outline-none focus:border-purple-500 transition-colors" />
            <button v-if="tagSearch" @click="tagSearch = ''"
              class="absolute right-7 top-1/2 -translate-y-1/2 text-gray-500 hover:text-gray-300 text-xs leading-none">✕</button>
          </div>
          <button @click="tagsExpanded = !tagsExpanded"
            class="flex-shrink-0 text-gray-500 hover:text-gray-300 transition-colors px-1"
            :title="tagsExpanded ? $t('header.tagListClose') : $t('header.tagListOpen')">
            <svg class="w-4 h-4 transition-transform duration-200" :class="tagsExpanded ? 'rotate-180' : ''" viewBox="0 0 16 16" fill="none">
              <path d="M4 6l4 4 4-4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
        </div>
        <!-- Collapsible tag list -->
        <div v-show="tagsExpanded" class="mt-2 max-h-52 overflow-y-auto scrollbar-hide flex flex-col gap-2">
          <!-- Muse section. Every render the studio makes stamps the cast onto
               the image, so this is the one filter that can answer 「この子の
               写真を全部」 — and it composes with every other filter here. -->
          <div v-if="characterFacets.length" class="flex items-start gap-2">
            <div class="text-[10px] text-sky-400/70 uppercase font-bold w-16 pt-1 shrink-0">Muse</div>
            <div class="flex flex-wrap gap-1.5 flex-1">
              <button v-for="c in characterFacets" :key="c.character_id"
                @click="toggleCharacter(c.character_id)"
                :class="activeCharacter === c.character_id
                  ? 'bg-sky-600 border border-sky-500 text-white'
                  : 'bg-gray-800 border border-transparent text-gray-400 hover:bg-gray-700'"
                class="flex-shrink-0 px-2.5 py-0.5 rounded-full text-xs transition-colors">
                {{ c.name || c.character_id.slice(0, 8) }}
                <span class="opacity-60 text-[10px] ml-1">{{ characterCount(c) }}</span>
              </button>
            </div>
          </div>

          <!-- Model section -->
          <div v-if="filteredModels.length" class="flex items-start gap-2">
            <div class="text-[10px] text-amber-500/70 uppercase font-bold w-16 pt-1 shrink-0">Model</div>
            <div class="flex flex-wrap gap-1.5 flex-1">
              <button v-for="m in filteredModels" :key="m.model" @click="toggleModel(m.model)"
                :class="activeModels.includes(m.model)
                  ? 'bg-amber-600 border border-amber-500 text-white'
                  : 'bg-gray-800 border border-transparent text-gray-400 hover:bg-gray-700'"
                class="flex-shrink-0 px-2.5 py-0.5 rounded-full text-xs transition-colors">
                {{ m.model.replace(/\.(safetensors|ckpt|pt)$/i, '') }}
                <span class="opacity-60 text-[10px] ml-1">{{ m.count }}</span>
              </button>
            </div>
          </div>
          <div v-for="(groupTags, catName) in filteredGroupedTags" :key="catName" class="flex items-start gap-2">
            <div v-if="catName" class="text-[10px] text-gray-400 uppercase font-bold w-16 pt-1 shrink-0">{{ catName }}</div>
            <div v-else class="w-0 shrink-0"></div>
            <div class="flex flex-wrap gap-1.5 flex-1">
              <button v-for="t in groupTags" :key="t.tag" @click="selectTag(t.tag)"
                :class="{
                   'bg-purple-600 border border-purple-500 text-white': tagsFilter[t.tag] === 'include',
                   'bg-red-700/80 border border-red-500/70 text-red-100 line-through': tagsFilter[t.tag] === 'exclude',
                   'bg-gray-800 border border-transparent text-gray-400 hover:bg-gray-700': !tagsFilter[t.tag]
                }"
                :title="tagsFilter[t.tag] === 'include' ? $t('header.filter.tagClickToExclude') : tagsFilter[t.tag] === 'exclude' ? $t('header.filter.tagClickToReset') : $t('header.filter.tagClickToInclude')"
                class="flex-shrink-0 px-2.5 py-0.5 rounded-full text-xs transition-colors">
                {{ t.tag }} <span class="opacity-60 text-[10px] ml-1">{{ t.count }}</span>
              </button>
            </div>
          </div>
          <p v-if="tagSearch && Object.keys(filteredGroupedTags).length === 0"
             class="text-xs text-gray-600 text-center py-2">{{ $t('header.filter.tagNotFound') }}</p>
        </div>
      </div>
    </header>

    <!-- ── Backend startup banner ── -->
    <div v-if="backendStatus !== 'ready'"
      class="flex items-center justify-center gap-3 px-4 py-3 bg-gray-900/95 border-b border-gray-800 text-sm text-gray-400">
      <svg class="w-4 h-4 animate-spin text-purple-400 shrink-0" fill="none" viewBox="0 0 24 24">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8z"/>
      </svg>
      <span v-if="backendStatus === 'connecting'">
        {{ $t('header.connecting') }}
        <span class="text-gray-500 ml-1">— {{ $t('header.connectingHint') }}</span>
      </span>
      <span v-else>{{ $t('header.starting') }}</span>
    </div>

    <!-- ── Search indexes still building ── -->
    <!-- **Say what the database is doing (2026-09-21).** Payload indexes are asked
         for with `wait=False`, so the app is up while Qdrant is still building them
         (a first boot after an update: tens of seconds each, thirty of them). Search
         works throughout — a filter is a scan until its index lands — so this is a
         note, not a block. -->
    <div v-if="backendStatus === 'ready' && indexProgress && indexProgress.ready < indexProgress.total"
      class="flex items-center justify-center gap-3 px-4 py-2 bg-gray-900/95 border-b border-gray-800 text-xs text-gray-400">
      <svg class="w-3.5 h-3.5 animate-spin text-purple-400 shrink-0" fill="none" viewBox="0 0 24 24">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8z"/>
      </svg>
      <span>{{ $t('header.indexing', { ready: indexProgress.ready, total: indexProgress.total }) }}</span>
    </div>

    <!-- ── Startup warnings banner ── -->
    <div v-if="!dismissedWarnings && backendActivity?.warnings?.length"
      class="px-4 py-3 bg-amber-900/80 border-b border-amber-700 text-sm text-amber-200">
      <div class="flex items-start justify-between gap-3 max-w-4xl mx-auto">
        <div class="flex items-start gap-2 min-w-0">
          <svg class="w-4 h-4 mt-0.5 shrink-0 text-amber-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 9v3m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/>
          </svg>
          <ul class="space-y-1 min-w-0">
            <!-- A warning is either a plain string or {key, params, text}: the key
                 says it in the reader's language, the text is the fallback. -->
            <li v-for="(w, i) in backendActivity.warnings" :key="i" class="break-words">{{ warningText(w) }}</li>
          </ul>
        </div>
        <button @click="dismissedWarnings = true"
          class="shrink-0 text-amber-400 hover:text-amber-200 transition-colors">
          <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
            <path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/>
          </svg>
        </button>
      </div>
    </div>

    <!-- ── Grid ── -->
    <main ref="mainEl" class="flex-1 min-h-0 p-2 overflow-y-auto">

      <!-- ── New images banner ── -->
      <Transition name="fade">
        <div v-if="pendingGalleryRefresh"
          class="sticky top-0 z-10 mb-2 flex items-center justify-center">
          <button
            @click="pendingGalleryRefresh = false; fetchImages(true); mainEl?.scrollTo({ top: 0, behavior: 'smooth' })"
            class="flex items-center gap-2 px-4 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium rounded-full shadow-lg transition-colors">
            <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"/>
            </svg>
            {{ $t('gallery.newImagesAvailable') }}
          </button>
        </div>
      </Transition>

      <!-- ── Folder list ── -->
      <template v-if="viewMode === 'folder' && activeDir === null">
        <div v-if="dirsLoading" class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
          <div v-for="i in 10" :key="`dsk-${i}`" class="rounded-xl bg-gray-900 ring-1 ring-gray-800 overflow-hidden">
            <div class="aspect-square bg-gray-800 animate-pulse"></div>
            <div class="p-2 space-y-1">
              <div class="h-3 bg-gray-700 animate-pulse rounded w-2/3"></div>
              <div class="h-3 bg-gray-700 animate-pulse rounded w-1/3"></div>
            </div>
          </div>
        </div>
        <div v-else class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
          <div v-for="dir in dirs" :key="dir.path_rel"
            @click="openDir(dir)"
            class="cursor-pointer rounded-xl overflow-hidden bg-gray-900 ring-1 ring-gray-800 hover:ring-yellow-600/60 transition-all duration-200 select-none">
            <div class="relative aspect-square bg-gray-800 overflow-hidden">
              <div v-if="dir.preview_sha256s.length >= 4" class="absolute inset-0 grid grid-cols-2 grid-rows-2 gap-0.5 p-0.5">
                <img v-for="sha in dir.preview_sha256s.slice(0,4)" :key="sha"
                  :src="`/api/thumbnails/${sha}.webp`"
                  class="w-full h-full object-cover rounded-sm" loading="lazy" />
              </div>
              <img v-else-if="dir.preview_sha256s.length"
                :src="`/api/thumbnails/${dir.preview_sha256s[0]}.webp`"
                class="absolute inset-0 w-full h-full object-cover" loading="lazy" />
              <div v-else class="absolute inset-0 flex items-center justify-center text-gray-600 text-4xl">📁</div>
              <span class="absolute top-1.5 right-1.5 text-yellow-400/80 text-sm pointer-events-none drop-shadow">📁</span>
            </div>
            <div class="px-2.5 py-2">
              <p class="text-xs text-gray-200 truncate font-medium">{{ dir.name || $t('gallery.rootFolder') }}</p>
              <p class="text-xs text-gray-500 mt-0.5">{{ $t('gallery.imageCount', { n: dir.count.toLocaleString() }) }}</p>
            </div>
          </div>
        </div>
        <p v-if="!dirsLoading && !dirs.length" class="text-center text-gray-600 mt-24 text-sm">{{ $t('gallery.noFolders') }}</p>
      </template>

      <!-- ── Images inside folder ── -->
      <template v-else-if="viewMode === 'folder' && activeDir !== null">
        <div class="flex items-center gap-2 mb-3">
          <button @click="closeDir"
            class="flex items-center gap-1.5 px-3 py-1.5 bg-gray-800 hover:bg-gray-700 border border-gray-700 rounded-lg text-xs text-gray-300 transition-colors">
            {{ $t('gallery.folderBack') }}
          </button>
          <span class="text-xs text-yellow-400/80">📁</span>
          <span class="text-xs text-gray-300 truncate">{{ activeDir || $t('gallery.rootFolder') }}</span>
        </div>
        <div class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 2xl:grid-cols-7 gap-2 items-start">
          <div v-for="img in images" :key="img.sha256"
            class="gallery-card cursor-pointer group rounded-lg overflow-hidden bg-gray-900 transition-all duration-200"
            :class="[
              selectedIds.has(img.sha256)
                ? 'ring-2 ring-purple-500 shadow-[0_0_14px_rgba(168,85,247,0.45)]'
                : 'ring-1 ring-gray-800 hover:ring-gray-700',
              hoveredThumbnailSha === img.sha256
                ? 'ring-2 ring-purple-400/80 shadow-[0_0_22px_rgba(168,85,247,0.65)] scale-[1.03]'
                : ''
            ]"
            @click="onImageClick(img)">
            <div class="relative bg-gray-800 h-48">
              <img :src="`/api/thumbnails/${img.sha256}.webp`" :alt="img.name"
                class="w-full h-full object-contain block group-hover:scale-[1.03] transition-transform duration-200"
                loading="lazy" />
              <div v-if="selectedIds.has(img.sha256)"
                class="absolute inset-0 bg-purple-500/10 pointer-events-none" />
              <div
                class="absolute top-1.5 left-1.5 w-5 h-5 rounded-full flex items-center justify-center transition-all duration-200 cursor-pointer z-10"
                :class="selectedIds.has(img.sha256)
                  ? 'bg-purple-500 border-2 border-purple-300 opacity-100 scale-100 shadow-[0_0_8px_rgba(168,85,247,0.8)]'
                  : 'bg-black/40 border-2 border-gray-400/70 opacity-0 group-hover:opacity-100 scale-90 group-hover:scale-100'"
                @click.stop="onCheckboxClick($event, img)">
                <svg v-if="selectedIds.has(img.sha256)" class="w-3 h-3 text-white" viewBox="0 0 12 12" fill="none">
                  <path d="M2 6l3 3 5-5" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
                </svg>
              </div>
              <div class="absolute top-1.5 right-1.5 flex flex-col items-end gap-0.5 pointer-events-none">
                <span v-if="img.batch_category === 'AI'"
                  class="px-1 py-0.5 bg-teal-600/80 rounded text-xs text-white leading-none">AI</span>
                <span v-if="img.batch_category === 'NR'"
                  class="px-1 py-0.5 bg-gray-500/80 rounded text-xs text-white leading-none">NR</span>
                <span v-if="img.embedding_status === 'done'"
                  class="px-1 py-0.5 bg-purple-600/80 rounded text-xs text-white leading-none">WD14</span>
              </div>
              <div v-if="img.match_count !== undefined || img._score !== undefined || alignmentCache.get(img.sha256)?.score !== undefined"
                class="absolute bottom-1.5 right-1.5 px-1 py-0.5 bg-black/60 rounded text-xs text-white/80 leading-none pointer-events-none flex flex-col items-end gap-0.5">
                <span v-if="img.match_count !== undefined">{{ img.match_count }}/{{ img.match_total }}&nbsp;({{ Math.round(img.match_count / img.match_total * 100) }}%)</span>
                <span v-if="img._score !== undefined" class="text-yellow-300/90">vec&nbsp;{{ Math.round(img._score * 100) }}%</span>
                <span v-if="alignmentCache.get(img.sha256)?.score !== undefined" class="text-orange-300/90">align&nbsp;{{ Math.round(alignmentCache.get(img.sha256).score * 100) }}%</span>
              </div>
            </div>
            <div class="px-2 py-1.5">
              <p class="text-xs text-gray-200 truncate leading-tight">{{ img.name }}</p>
              <p class="text-xs text-gray-500 mt-0.5 leading-tight">file {{ formatSize(img.size) }}&nbsp;&nbsp;{{ formatMtime(img.mtime) }}</p>
              <div class="flex items-center mt-1" @click.stop>
                <button v-for="n in 5" :key="n" @click="setImageRating(img, n)"
                  class="text-sm leading-none transition-colors px-0.5"
                  :class="img.star_rating >= n ? 'text-yellow-400' : 'text-gray-700 hover:text-yellow-400/60'">★</button>
              </div>
            </div>
          </div>
          <template v-if="loading">
            <div v-for="i in 24" :key="`fsk-${i}`" class="rounded-lg overflow-hidden bg-gray-900 ring-1 ring-gray-800">
              <div class="bg-gray-800 animate-pulse h-48"></div>
              <div class="px-2 py-1.5 space-y-1">
                <div class="h-3 bg-gray-700 animate-pulse rounded w-3/4"></div>
                <div class="h-3 bg-gray-700 animate-pulse rounded w-1/2"></div>
              </div>
            </div>
          </template>
        </div>
        <p v-if="!loading && !images.length" class="text-center text-gray-600 mt-24 text-sm">{{ $t('gallery.folderEmpty') }}</p>
      </template>

      <!-- ── Flat view (existing) ── -->
      <template v-else>
        <div class="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 2xl:grid-cols-7 gap-2 items-start">
          <div v-for="img in images" :key="img.sha256"
            class="gallery-card cursor-pointer group rounded-lg overflow-hidden bg-gray-900 transition-all duration-200"
            :class="[
              selectedIds.has(img.sha256)
                ? 'ring-2 ring-purple-500 shadow-[0_0_14px_rgba(168,85,247,0.45)]'
                : 'ring-1 ring-gray-800 hover:ring-gray-700',
              hoveredThumbnailSha === img.sha256
                ? 'ring-2 ring-purple-400/80 shadow-[0_0_22px_rgba(168,85,247,0.65)] scale-[1.03]'
                : ''
            ]"
            @click="onImageClick(img)">
            <div class="relative bg-gray-800 h-48">
              <img :src="`/api/thumbnails/${img.sha256}.webp`" :alt="img.name"
                class="w-full h-full object-contain block group-hover:scale-[1.03] transition-transform duration-200"
                loading="lazy" />

              <!-- Selected overlay -->
              <div v-if="selectedIds.has(img.sha256)"
                class="absolute inset-0 bg-purple-500/10 pointer-events-none" />

              <!-- Checkbox -->
              <div
                class="absolute top-1.5 left-1.5 w-5 h-5 rounded-full flex items-center justify-center transition-all duration-200 cursor-pointer z-10"
                :class="selectedIds.has(img.sha256)
                  ? 'bg-purple-500 border-2 border-purple-300 opacity-100 scale-100 shadow-[0_0_8px_rgba(168,85,247,0.8)]'
                  : 'bg-black/40 border-2 border-gray-400/70 opacity-0 group-hover:opacity-100 scale-90 group-hover:scale-100'"
                @click.stop="onCheckboxClick($event, img)">
                <svg v-if="selectedIds.has(img.sha256)" class="w-3 h-3 text-white" viewBox="0 0 12 12" fill="none">
                  <path d="M2 6l3 3 5-5" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
                </svg>
              </div>

              <div class="absolute top-1.5 right-1.5 flex flex-col items-end gap-0.5 pointer-events-none">
                <span v-if="img.batch_category === 'AI'"
                  class="px-1 py-0.5 bg-teal-600/80 rounded text-xs text-white leading-none">AI</span>
                <span v-if="img.batch_category === 'NR'"
                  class="px-1 py-0.5 bg-gray-500/80 rounded text-xs text-white leading-none">NR</span>
                <span v-if="img.embedding_status === 'done'"
                  class="px-1 py-0.5 bg-purple-600/80 rounded text-xs text-white leading-none">WD14</span>
              </div>
              <div v-if="img.match_count !== undefined || img._score !== undefined || alignmentCache.get(img.sha256)?.score !== undefined"
                class="absolute bottom-1.5 right-1.5 px-1 py-0.5 bg-black/60 rounded text-xs text-white/80 leading-none pointer-events-none flex flex-col items-end gap-0.5">
                <span v-if="img.match_count !== undefined">{{ img.match_count }}/{{ img.match_total }}&nbsp;({{ Math.round(img.match_count / img.match_total * 100) }}%)</span>
                <span v-if="img._score !== undefined" class="text-yellow-300/90">vec&nbsp;{{ Math.round(img._score * 100) }}%</span>
                <span v-if="alignmentCache.get(img.sha256)?.score !== undefined" class="text-orange-300/90">align&nbsp;{{ Math.round(alignmentCache.get(img.sha256).score * 100) }}%</span>
              </div>
            </div>
            <div class="px-2 py-1.5">
              <p class="text-xs text-gray-200 truncate leading-tight">{{ img.name }}</p>
              <p class="text-xs text-gray-500 mt-0.5 leading-tight">file {{ formatSize(img.size) }}&nbsp;&nbsp;{{ formatMtime(img.mtime) }}</p>
              <div class="flex items-center mt-1" @click.stop>
                <button v-for="n in 5" :key="n" @click="setImageRating(img, n)"
                  class="text-sm leading-none transition-colors px-0.5"
                  :class="img.star_rating >= n ? 'text-yellow-400' : 'text-gray-700 hover:text-yellow-400/60'">★</button>
              </div>
            </div>
          </div>

          <!-- Skeletons -->
          <template v-if="loading">
            <div v-for="i in 24" :key="`sk-${i}`" class="rounded-lg overflow-hidden bg-gray-900 ring-1 ring-gray-800">
              <div class="bg-gray-800 animate-pulse h-48"></div>
              <div class="px-2 py-1.5 space-y-1">
                <div class="h-3 bg-gray-700 animate-pulse rounded w-3/4"></div>
                <div class="h-3 bg-gray-700 animate-pulse rounded w-1/2"></div>
              </div>
            </div>
          </template>
        </div>
        <div ref="sentinel" class="h-8" />
        <p v-if="!loading && images.length===0 && !isSearchMode && backendStatus === 'ready'" class="text-center text-gray-600 mt-24 text-sm">
          {{ $t('gallery.noImages') }}
        </p>
        <p v-else-if="!loading && images.length===0 && !isSearchMode && backendStatus !== 'ready'" class="text-center text-gray-600 mt-24 text-sm">
          {{ $t('gallery.starting') }}
        </p>
        <div v-if="!loading && images.length===0 && isSearchMode" class="text-center text-gray-600 mt-24 text-sm space-y-1">
          <p>{{ $t('gallery.noResults') }}</p>
          <p class="text-xs text-gray-700">
            <span v-if="searchQuery">「{{ searchQuery }}」</span>
            <span v-if="searchQuery && activeTags.length"> + </span>
            <span v-if="activeTags.length">{{ $t('gallery.searchTag', { tag: activeTags.join(', ') }) }}</span>
          </p>
        </div>
      </template>

    </main>

    <!-- ── Prompt Refine Panel (2-pane) ── -->
    <Teleport to="body">
      <!-- **Refine sits one tier above the panels (2026-09-20).** It is opened
           from Inspire ("Refine with this") and from Invoke, and every panel
           teleports to <body> at --z-panel — so the one mounted last, which is
           Inspire, painted over it and the button looked dead. -->
      <div v-if="showRefine" class="fixed inset-0 z-[var(--z-panel-over)] bg-black/90 flex items-center justify-center p-3"
        @mousedown.self="refineOverlayMousedownOnBg = true"
        @mouseup.self="if (refineOverlayMousedownOnBg) showRefine = false; refineOverlayMousedownOnBg = false"
        @mouseleave="refineOverlayMousedownOnBg = false">
        <div class="bg-gray-900 rounded-2xl w-full max-w-6xl shadow-2xl border border-gray-800 h-[95vh] flex flex-col overflow-hidden"
          @mousedown="refineOverlayMousedownOnBg = false">

          <!-- Header -->
          <div class="flex items-center justify-between px-6 py-4 border-b border-gray-800 flex-shrink-0">
            <div class="flex items-center gap-3">
              <span class="text-lg">✨</span>
              <h2 class="font-semibold text-gray-100 text-base">{{ $t('refine.title') }}</h2>
              <span class="text-xs text-gray-500 bg-gray-800 px-2 py-0.5 rounded-full">{{ $t('refine.refCount', { n: selectedCount }) }}</span>
              <!-- Phase badge -->
              <span v-if="refinePhase === 'llm'"
                class="flex items-center gap-1.5 text-xs text-purple-300 bg-purple-900/40 border border-purple-700/40 px-2 py-0.5 rounded-full">
                <span class="w-1.5 h-1.5 rounded-full bg-purple-400 inline-block"></span>
                {{ $t('refine.phaseLlm') }}
              </span>
              <span v-else-if="refinePhase === 'comfy'"
                class="flex items-center gap-1.5 text-xs text-blue-300 bg-blue-900/40 border border-blue-700/40 px-2 py-0.5 rounded-full">
                <span class="w-1.5 h-1.5 rounded-full bg-blue-400 inline-block"></span>
                {{ $t('refine.phaseComfy') }}
              </span>
              <span v-else-if="refinePhase === 'done' && comfyGeneratedImages.length"
                class="flex items-center gap-1.5 text-xs text-green-300 bg-green-900/40 border border-green-700/40 px-2 py-0.5 rounded-full">
                {{ $t('refine.phaseDone', { n: comfyGeneratedImages.length }) }}
              </span>
              <span v-if="refineDirectPrompt !== null"
                class="flex items-center gap-1.5 text-xs text-cyan-300 bg-cyan-900/40 border border-cyan-700/40 px-2 py-0.5 rounded-full">
                <span class="w-1.5 h-1.5 rounded-full bg-cyan-400 inline-block"></span>
                {{ $t('refine.modeBadgeBypass') }}
              </span>
            </div>
            <div class="flex items-center gap-2">
              <button v-if="showInspire && brainstormText"
                @click="showRefine = false"
                class="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-900/50 hover:bg-indigo-800/70 border border-indigo-700/40 rounded-lg text-xs text-indigo-300 hover:text-indigo-100 transition-colors">
                {{ $t('inspire.backToBrainstorm') }}
              </button>
              <button @click="showRefine = false" class="text-gray-500 hover:text-gray-200 text-xl leading-none w-8 h-8 flex items-center justify-center rounded-lg hover:bg-gray-800 transition-colors">✕</button>
            </div>
          </div>

          <!-- 2-pane body -->
          <div class="flex flex-1 min-h-0 divide-x divide-gray-800">

            <!-- ── Left Pane: Settings + Prompt output ── -->
            <div class="w-[420px] flex-shrink-0 flex flex-col min-h-0">
              <div class="overflow-y-auto flex-1 p-5 space-y-4">

                <!-- Direct prompt banner -->
                <Transition
                  enter-active-class="transition-all duration-200"
                  enter-from-class="opacity-0 -translate-y-2"
                  enter-to-class="opacity-100 translate-y-0"
                  leave-active-class="transition-all duration-150"
                  leave-from-class="opacity-100 translate-y-0"
                  leave-to-class="opacity-0 -translate-y-2">
                  <div v-if="refineDirectPrompt !== null"
                    class="bg-cyan-950/60 border border-cyan-600/50 rounded-xl p-3.5 space-y-2.5">
                    <div class="flex items-start justify-between gap-2">
                      <div class="flex items-center gap-2 min-w-0">
                        <span class="text-base shrink-0">{{
                          refineDirectPromptSource.startsWith('inversion') ? '🪞'
                          : refineDirectPromptSource === 'history' ? '📜'
                          : refineDirectPromptSource === 'invoke'  ? '✨'
                          : refineDirectPromptSource === 'detail'  ? '🎨'
                          : '📥'
                        }}</span>
                        <div class="min-w-0">
                          <p class="text-xs font-semibold text-cyan-300">{{
                            refineDirectPromptSource.startsWith('inversion') ? $t('refine.directFromInversion')
                            : refineDirectPromptSource === 'history' ? $t('refine.directFromHistory')
                            : refineDirectPromptSource === 'invoke'  ? $t('refine.directFromInvoke')
                            : refineDirectPromptSource === 'detail'  ? $t('refine.directFromDetail')
                            : $t('refine.directFromDirect')
                          }}</p>
                          <p class="text-[10px] text-cyan-600 mt-0.5">
                            <template v-if="refineDirectPromptSource.startsWith('inversion')">{{ refineDirectPromptSource === 'inversion-tags' ? $t('refine.directFormatTags') : $t('refine.directFormatProse') }} </template>{{ $t('refine.directBypassNote') }}
                          </p>
                        </div>
                      </div>
                      <button @click="refineDirectPrompt = null; refineDirectPromptSource = ''; refineDirectNegativePrompt = ''"
                        class="shrink-0 text-[10px] text-cyan-700 hover:text-cyan-400 px-2 py-1 bg-cyan-900/40 hover:bg-cyan-800/50 rounded-lg border border-cyan-800/40 transition-colors">
                        {{ $t('refine.directClear') }}
                      </button>
                    </div>
                    <div class="bg-cyan-900/20 border border-cyan-800/30 rounded-lg px-3 py-2 max-h-20 overflow-y-auto">
                      <p class="text-[10px] text-cyan-200/70 font-mono leading-relaxed break-all">{{ refineDirectPrompt }}</p>
                    </div>
                    <div v-if="refineDirectNegativePrompt"
                      class="bg-rose-900/20 border border-rose-800/30 rounded-lg px-3 py-2 max-h-20 overflow-y-auto">
                      <p class="text-[9px] text-rose-500/60 mb-1">{{ $t('refine.negativeLabel') }}</p>
                      <p class="text-[10px] text-rose-200/60 font-mono leading-relaxed break-all">{{ refineDirectNegativePrompt }}</p>
                    </div>
                    <p class="text-[10px] text-cyan-700">{{ $t('refine.directClearHint') }}</p>
                  </div>
                </Transition>

                <!-- Ollama offline banner -->
                <Transition
                  enter-active-class="transition-all duration-200"
                  enter-from-class="opacity-0 -translate-y-2"
                  enter-to-class="opacity-100 translate-y-0"
                  leave-active-class="transition-all duration-150"
                  leave-from-class="opacity-100 translate-y-0"
                  leave-to-class="opacity-0 -translate-y-2">
                  <div v-if="ollamaOffline && refineDirectPrompt === null"
                    class="bg-amber-950/60 border border-amber-700/40 rounded-xl p-3.5 space-y-2">
                    <div class="flex items-center gap-2">
                      <span class="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse flex-shrink-0"></span>
                      <p class="text-xs font-semibold text-amber-300">{{ $t('refine.ollamaOfflineTitle') }}</p>
                    </div>
                    <p class="text-[10px] text-amber-500/80 leading-relaxed">{{ $t('refine.ollamaOfflineHint') }}</p>
                    <p class="text-[10px] text-amber-600 italic">{{ $t('refine.ollamaOfflineDirectHint') }}</p>
                  </div>
                </Transition>

                <!-- Instruction -->
                <div>
                  <label class="text-xs text-gray-500 mb-1 block">{{ $t('refine.extraHint') }}</label>
                  <div class="flex gap-1.5">
                    <input v-model="refineInstruction" type="text"
                      :placeholder="$t('refine.extraPlaceholder')"
                      :disabled="refining"
                      class="flex-1 min-w-0 bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-100 placeholder-gray-500 focus:outline-none focus:border-purple-500 disabled:opacity-50" />
                    <button @click="showInstructionModal = true" :disabled="refining"
                      class="flex-shrink-0 px-2.5 py-2 bg-gray-800 hover:bg-gray-700 border border-gray-700 rounded-lg text-gray-400 hover:text-gray-200 transition-colors disabled:opacity-50"
                      :title="$t('refine.longInputTitle')">
                      <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                        <path stroke-linecap="round" stroke-linejoin="round" d="M4 8h16M4 12h10M4 16h6M15 13l4 4-4 4m4-4H9" />
                      </svg>
                    </button>
                  </div>
                  <p v-if="refineInstructionMode !== 'none'" class="mt-1.5 text-[10px] text-gray-600 whitespace-pre-line leading-relaxed">{{ $t('refine.instructionTextHint') }}</p>
                </div>

                <!-- Section 2: Output style -->
                <details :open="refineDirectPrompt === null" class="group border rounded-xl overflow-hidden transition-colors"
                  :class="refineDirectPrompt !== null ? 'border-gray-800/40 opacity-50 pointer-events-none' : 'border-gray-800'">
                  <summary class="px-4 py-3 bg-gray-800/40 text-xs font-semibold text-gray-400 uppercase tracking-wide cursor-pointer list-none flex items-center justify-between hover:bg-gray-800/70 transition-colors">
                    <span class="flex items-center gap-2">
                      {{ $t('refine.outputStyle') }}
                      <span v-if="refineDirectPrompt !== null" class="text-[9px] text-cyan-600 normal-case font-normal">{{ $t('refine.directSkipping') }}</span>
                    </span>
                    <span class="text-gray-600 group-open:rotate-180 transition-transform">▼</span>
                  </summary>
                  <div class="p-4 space-y-4">
                    <!-- Output style: natural / danbooru / detailed / moss -->
                    <div class="grid grid-cols-2 gap-2">
                      <button @click="refineStyle = 'natural'" :disabled="refining"
                        :class="refineStyle === 'natural' ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                        class="py-2.5 px-3 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                        <div class="font-semibold">{{ $t('refine.styleNaturalLabel') }}</div>
                        <div class="text-gray-500 font-normal mt-0.5">FLUX / Anima</div>
                      </button>
                      <button @click="refineStyle = 'danbooru'" :disabled="refining"
                        :class="refineStyle === 'danbooru' ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                        class="py-2.5 px-3 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                        <div class="font-semibold">{{ $t('refine.styleDanbooruLabel') }}</div>
                        <div class="text-gray-500 font-normal mt-0.5">{{ $t('refine.styleDanbooruDesc') }}</div>
                      </button>
                      <button @click="refineStyle = 'detailed'" :disabled="refining"
                        :class="refineStyle === 'detailed' ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                        class="py-2.5 px-3 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                        <div class="font-semibold">{{ $t('refine.styleDetailedLabel') }}</div>
                        <div class="text-gray-500 font-normal mt-0.5">{{ $t('refine.styleDetailedDesc') }}</div>
                      </button>
                      <button @click="refineStyle = 'moss'; refineNegative = true" :disabled="refining"
                        :class="refineStyle === 'moss' ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                        class="py-2.5 px-3 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                        <div class="font-semibold">{{ $t('refine.styleMossLabel') }}</div>
                        <div class="text-gray-500 font-normal mt-0.5">{{ $t('refine.styleMossDesc') }}</div>
                      </button>
                    </div>

                    <!-- MOSS-Image: which of its three prompt kinds -->
                    <div v-if="refineMoss" class="border border-emerald-900/50 bg-emerald-950/20 rounded-xl p-3">
                      <p class="text-[11px] font-semibold text-emerald-300 mb-2">{{ $t('refine.mossFormatLabel') }}</p>
                      <div class="grid grid-cols-3 gap-2">
                        <button v-for="f in ['caption', 'layout', 'tags']" :key="f"
                          @click="refineMossFormat = f" :disabled="refining"
                          :class="refineMossFormat === f ? 'bg-emerald-900/60 border-emerald-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                          <div class="font-semibold">{{ $t('refine.mossFormat_' + f) }}</div>
                          <div class="text-gray-500 font-normal mt-0.5 text-[10px]">{{ $t('refine.mossFormat_' + f + 'Desc') }}</div>
                        </button>
                      </div>
                    </div>

                    <!-- Krea 2 visual script: how the picture is read, in the order it is decided -->
                    <div v-if="refineKrea" class="border border-sky-900/50 bg-sky-950/20 rounded-xl p-3 space-y-4">
                      <p class="text-[11px] font-semibold text-sky-300">🗺 {{ refineMoss ? $t('refine.mossSetup') : $t('refine.kreaSetup') }}</p>

                      <div>
                        <p class="text-xs text-gray-300 mb-2"><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('medium') }}</span>{{ $t('refine.visualMediumLabel') }}</p>
                                            <div class="grid grid-cols-3 gap-2">
                        <button v-for="m in ['', 'anime', 'photo']" :key="m || 'auto'"
                          @click="refineVisualMedium = m" :disabled="refining"
                          :class="refineVisualMedium === m ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-center">
                          {{ $t('refine.visualMedium_' + (m || 'auto')) }}
                        </button>
                      </div>
                      <p class="text-[10px] text-gray-600 mt-1.5">{{ $t('refine.visualMediumDesc') }}</p>
                      </div>

                      <div v-if="selectedCount >= 2">
                        <p class="text-xs text-gray-300 mb-2"><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('combine') }}</span>{{ $t('refine.combineLabel') }}</p>
                                            <div class="grid grid-cols-2 gap-2">
                        <button v-for="m in ['merge', 'coexist']" :key="m"
                          @click="refineCombineMode = m" :disabled="refining"
                          :class="refineCombineMode === m ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                          <div class="font-semibold">{{ $t('refine.combine_' + m) }}</div>
                          <div class="text-gray-500 font-normal mt-0.5 text-[10px]">{{ $t('refine.combine_' + m + 'Desc') }}</div>
                        </button>
                      </div>
                      </div>

                      <div>
                        <p class="text-xs text-gray-300 mb-2"><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('world') }}</span>{{ $t('refine.worldLabel') }}</p>
                                            <div class="grid grid-cols-2 gap-2">
                        <button v-for="m in ['blend', 'fuse']" :key="m"
                          @click="refineWorldMode = m" :disabled="refining"
                          :class="refineWorldMode === m ? 'bg-teal-900/60 border-teal-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                          <div class="font-semibold">{{ $t('refine.world_' + m) }}</div>
                          <div class="text-gray-500 font-normal mt-0.5 text-[10px]">{{ $t('refine.world_' + m + 'Desc') }}</div>
                        </button>
                      </div>
                        <div v-if="refineWorldMode === 'fuse'" class="mt-3 pl-3 border-l-2 border-teal-700/50">
                          <label class="text-xs text-gray-400 flex justify-between mb-1.5">
                            <span>⚗️ {{ $t('refine.chaos') }}</span>
                            <span class="text-teal-400 font-mono">{{ Math.round(refineDivergence * 100) }}%</span>
                          </label>
                          <input v-model.number="refineDivergence" type="range" min="0" max="1" step="0.05"
                            :disabled="refining" class="w-full accent-teal-500 disabled:opacity-50" />
                          <p class="text-[10px] text-gray-500 mt-1">{{ $t('refine.chaosDesc') }}</p>
                        </div>
                      </div>

                      <div>
                        <p class="text-xs text-gray-300 mb-2"><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('staging') }}</span>{{ $t('refine.stagingLabel') }}</p>
                        <div class="grid grid-cols-3 gap-2">
                          <button v-for="m in ['read', 'move', 'restage']" :key="m"
                            @click="refineStaging = m" :disabled="refining"
                            :class="refineStaging === m ? 'bg-rose-900/60 border-rose-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                            class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                            <div class="font-semibold">{{ $t('refine.staging_' + m) }}</div>
                            <div class="text-gray-500 font-normal mt-0.5 text-[10px]">{{ $t('refine.staging_' + m + 'Desc') }}</div>
                          </button>
                        </div>
                      </div>

                      <div>
                        <p class="text-xs text-gray-300 mb-2"><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('props') }}</span>{{ $t('refine.propsLabel') }}</p>
                        <div class="grid grid-cols-3 gap-2">
                          <button v-for="m in ['keep', 'simplify', 'elaborate']" :key="m"
                            @click="refineProps = m" :disabled="refining"
                            :class="refineProps === m ? 'bg-rose-900/60 border-rose-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                            class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-left">
                            <div class="font-semibold">{{ $t('refine.props_' + m) }}</div>
                            <div class="text-gray-500 font-normal mt-0.5 text-[10px]">{{ $t('refine.props_' + m + 'Desc') }}</div>
                          </button>
                        </div>
                      </div>

                      <div class="flex items-center justify-between">
                        <div>
                          <p class="text-xs text-gray-300"><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('hints') }}</span>{{ $t('refine.wd14HintsLabel') }}</p>
                          <p class="text-[10px] text-gray-500 mt-0.5">{{ $t('refine.wd14HintsDesc') }}</p>
                        </div>
                        <button @click="refineWd14Hints = !refineWd14Hints" :disabled="refining"
                          :class="refineWd14Hints ? 'bg-sky-600' : 'bg-gray-700'"
                          class="relative w-10 h-5 rounded-full transition-colors disabled:opacity-50 flex-shrink-0 ml-4">
                          <span :class="refineWd14Hints ? 'translate-x-5' : 'translate-x-0.5'"
                            class="absolute top-0.5 w-4 h-4 bg-white rounded-full shadow transition-transform block"></span>
                        </button>
                      </div>
                      <div v-if="refineWd14Hints" class="-mt-2 pl-3 border-l-2 border-sky-700/50">
                        <label class="text-xs text-gray-400 flex justify-between mb-1.5">
                          <span>{{ $t('refine.wd14HintMinScore') }}</span>
                          <span class="text-sky-400 font-mono">{{ refineWd14HintMinScore.toFixed(2) }}</span>
                        </label>
                        <input v-model.number="refineWd14HintMinScore" type="range" min="0.35" max="0.95" step="0.05"
                          :disabled="refining" class="w-full accent-sky-500 disabled:opacity-50" />
                        <p class="text-[10px] text-gray-500 mt-1">{{ $t('refine.wd14HintMinScoreDesc') }}</p>
                      </div>

                      <div v-if="!refineMossLayout">
                        <label class="text-xs text-gray-300 flex justify-between mb-1.5">
                          <span><span class="inline-block w-4 text-sky-400 font-semibold">{{ kreaStepNo('length') }}</span>{{ $t('refine.proseLength') }}</span>
                          <span class="text-purple-400 font-mono">{{ refineProseParagraphs }}{{ $t('refine.proseLengthUnit') }}</span>
                        </label>
                        <input v-model.number="refineProseParagraphs" type="range" min="3" max="7" step="1"
                          :disabled="refining" class="w-full accent-purple-500 disabled:opacity-50" />
                      </div>
                    </div>

                    <!-- Instruction mode: none / basic / enhanced -->
                    <div>
                      <p class="text-xs text-gray-400 mb-2">{{ $t('refine.instructionModeLabel') }}</p>
                      <div class="grid grid-cols-3 gap-2">
                        <button @click="refineInstructionMode = 'none'" :disabled="refining"
                          :class="refineInstructionMode === 'none' ? 'bg-gray-700 border-gray-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-500 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-center">
                          {{ $t('refine.instructionModeNone') }}
                        </button>
                        <button @click="refineInstructionMode = 'basic'" :disabled="refining"
                          :class="refineInstructionMode === 'basic' ? 'bg-purple-900/60 border-purple-500 text-white' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-center">
                          {{ $t('refine.instructionModeBasic') }}
                        </button>
                        <button @click="refineInstructionMode = 'enhanced'" :disabled="refining"
                          :class="refineInstructionMode === 'enhanced' ? 'bg-amber-900/60 border-amber-500 text-amber-200' : 'bg-gray-800 border-gray-700 text-gray-400 hover:border-gray-500'"
                          class="py-1.5 px-2 border rounded-lg text-xs font-medium transition-colors disabled:opacity-50 text-center">
                          {{ $t('refine.instructionModeEnhanced') }}
                        </button>
                      </div>
                      <p class="text-[10px] text-gray-600 mt-1.5">{{ $t('refine.instructionModeDesc_' + refineInstructionMode) }}</p>
                    </div>
                    <div v-if="!refineKrea || refineMoss" class="flex items-center justify-between"
                      :class="refineDirectPrompt !== null ? 'opacity-50 pointer-events-none' : ''">
                      <div>
                        <p class="text-xs text-gray-300">{{ $t('refine.negPrompt') }}</p>
                        <p class="text-xs text-gray-600 mt-0.5">{{ refineDirectPrompt !== null ? $t('refine.negPromptFromInversion') : refineMoss ? $t('refine.negPromptMoss') : refineKrea ? $t('refine.negPromptKrea') : $t('refine.negPromptDesc') }}</p>
                      </div>
                      <button @click="refineNegative = !refineNegative" :disabled="refining || refineDirectPrompt !== null || (refineKrea && !refineMoss)"
                        :class="refineNegative ? 'bg-purple-600' : 'bg-gray-700'"
                        class="relative w-10 h-5 rounded-full transition-colors disabled:opacity-50 flex-shrink-0 ml-4">
                        <span :class="refineNegative ? 'translate-x-5' : 'translate-x-0.5'"
                          class="absolute top-0.5 w-4 h-4 bg-white rounded-full shadow transition-transform block"></span>
                      </button>
                    </div>
                    <!-- Conflict tag suppression -->
                    <div v-if="!refineKrea" class="flex items-center justify-between">
                      <div>
                        <p class="text-xs text-gray-300">{{ $t('refine.suppressConflictTags') }}</p>
                        <p class="text-xs text-gray-600 mt-0.5">{{ $t('refine.suppressConflictTagsDesc') }}</p>
                      </div>
                      <button @click="refineSuppressConflict = !refineSuppressConflict" :disabled="refining || refineKrea"
                        :class="refineSuppressConflict ? 'bg-amber-600' : 'bg-gray-700'"
                        class="relative w-10 h-5 rounded-full transition-colors disabled:opacity-50 flex-shrink-0 ml-4">
                        <span :class="refineSuppressConflict ? 'translate-x-5' : 'translate-x-0.5'"
                          class="absolute top-0.5 w-4 h-4 bg-white rounded-full shadow transition-transform block"></span>
                      </button>
                    </div>
                  </div>
                </details>

                <!-- Section 1: Ollama controls -->
                <details open class="group border rounded-xl overflow-hidden transition-colors"
                  :class="refineDirectPrompt !== null ? 'border-gray-800/40 opacity-50' : 'border-gray-800'">
                  <summary class="px-4 py-3 bg-gray-800/40 text-xs font-semibold text-gray-400 uppercase tracking-wide cursor-pointer list-none flex items-center justify-between hover:bg-gray-800/70 transition-colors">
                    <span class="flex items-center gap-2">
                      <template v-if="refineExternal">
                        {{ $t('refine.externalControl') }}
                        <span class="text-[9px] text-sky-400 normal-case font-normal font-mono">{{ refineRoute.model || refineRoute.vision_model }}</span>
                      </template>
                      <template v-else>
                        {{ $t('refine.ollamaControl') }}
                        <span v-if="refineRoute.model" class="text-[9px] text-sky-400 normal-case font-normal font-mono">{{ refineRoute.model }}</span>
                      </template>
                      <span v-if="refineDirectPrompt !== null" class="text-[9px] text-cyan-600 normal-case font-normal">{{ $t('refine.directSkipping') }}</span>
                      <span v-else-if="ollamaOffline && !refineExternal" class="text-[9px] text-amber-500 normal-case font-normal flex items-center gap-1">
                        <span class="w-1 h-1 rounded-full bg-amber-500 animate-pulse inline-block"></span>
                        {{ $t('refine.ollamaOfflineBadge') }}
                      </span>
                    </span>
                    <span class="text-gray-600 group-open:rotate-180 transition-transform">▼</span>
                  </summary>
                  <div class="p-4 space-y-4">
                    <div>
                      <label class="text-xs text-gray-500 flex justify-between mb-1.5">
                        <span>{{ $t('refine.temperature') }}</span>
                        <span class="font-mono flex items-center gap-1.5">
                          <template v-if="refineTempIsServerDefault">
                            <span class="text-sky-400">{{ refineServerTemp !== null ? refineServerTemp.toFixed(1) : '—' }}</span>
                            <span class="text-[9px] text-sky-500/80 font-sans">{{ $t('refine.tempServerDefault') }}</span>
                          </template>
                          <template v-else>
                            <span class="text-purple-400">{{ refineTemp.toFixed(1) }}</span>
                            <button v-if="refineExternal" @click="refineTempOverride = false" :disabled="refining"
                              class="text-[9px] text-gray-500 hover:text-gray-300 font-sans underline">{{ $t('refine.tempResetToServer') }}</button>
                          </template>
                        </span>
                      </label>
                      <input v-model.number="refineTemp" type="range" min="0.0" max="1.5" step="0.1"
                        @input="refineTempOverride = true"
                        :disabled="refining || refineDirectPrompt !== null" class="w-full accent-purple-500 disabled:opacity-50" />
                      <p v-if="refineTempIsServerDefault && refineServerTemp === null" class="text-[10px] text-gray-500 mt-1">{{ $t('refine.tempServerUnknown') }}</p>
                      <div class="flex justify-between text-xs text-gray-600 mt-0.5">
                        <span>{{ $t('refine.tempLow') }}</span><span>{{ $t('refine.tempHigh') }}</span>
                      </div>
                    </div>
                    <div v-if="!refineKrea">
                      <label class="text-xs text-gray-500 flex justify-between mb-1.5">
                        <span :title="$t('refine.divergenceTitle')">⚗️ {{ refineKrea ? $t('refine.chaos') : $t('refine.divergence') }}</span>
                        <span class="text-teal-400 font-mono">{{ Math.round(refineDivergence * 100) }}%</span>
                      </label>
                      <input v-model.number="refineDivergence" type="range" min="0" max="1" step="0.05"
                        :disabled="refining || refineDirectPrompt !== null || !refineChaosOn" class="w-full accent-teal-500 disabled:opacity-50" />
                      <p v-if="refineKrea" class="text-[10px] text-gray-500 mt-1">{{ refineChaosOn ? $t('refine.chaosDesc') : $t('refine.chaosOff') }}</p>
                      <div class="flex justify-between text-xs text-gray-600 mt-0.5">
                        <span>{{ $t('refine.divergenceLow') }}</span><span>{{ $t('refine.divergenceHigh') }}</span>
                      </div>
                      <p v-if="refineMutationTags.length" class="text-[10px] text-teal-500/80 mt-1 break-all">
                        {{ $t('refine.mutationTags') }}: {{ refineMutationTags.join(', ') }}
                      </p>
                    </div>
                    <div>
                      <label class="text-xs text-gray-500 block mb-1" :title="$t('refine.emotionShiftTip')">
                        🌒 {{ $t('refine.emotionShift') }}
                      </label>
                      <select v-model="refineEmotionShift" :disabled="refining || refineDirectPrompt !== null"
                        class="w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-indigo-500 disabled:opacity-50">
                        <option value="">{{ $t('refine.emotionShiftOff') }}</option>
                        <option v-for="em in REFINE_EMOTIONS" :key="em" :value="em">{{ $t(`inspire.emotion.${em}`) }}</option>
                      </select>
                    </div>
                    <div v-if="refineStyle === 'natural'">
                      <label class="text-xs text-gray-500 block mb-1" :title="$t('refine.variationTip')">
                        🎲 {{ $t('refine.variationCount') }}
                      </label>
                      <div class="flex gap-1">
                        <button v-for="n in [1, 2, 3]" :key="n"
                          @click="refineVariationCount = n"
                          :disabled="refining || refineDirectPrompt !== null"
                          :class="refineVariationCount === n
                            ? 'bg-purple-700/60 border-purple-500/60 text-purple-200'
                            : 'bg-gray-800/60 border-gray-700/40 text-gray-500 hover:text-gray-300'"
                          class="flex-1 py-1.5 rounded-lg border text-xs transition disabled:opacity-50">
                          {{ n }}
                        </button>
                      </div>
                    </div>
                    <div v-if="refineStyle === 'natural'">
                      <label class="text-xs text-gray-500 flex justify-between mb-1.5" :title="$t('refine.proseLengthTip')">
                        <span>{{ $t('refine.proseLength') }}</span>
                        <span class="text-purple-400 font-mono">{{ refineProseParagraphs }}{{ $t('refine.proseLengthUnit') }}</span>
                      </label>
                      <input v-model.number="refineProseParagraphs" type="range" min="3" max="7" step="1"
                        :disabled="refining || refineDirectPrompt !== null"
                        class="w-full accent-purple-500 disabled:opacity-50" />
                      <div class="flex justify-between text-xs text-gray-600 mt-0.5">
                        <span>{{ $t('refine.proseLengthShort') }}</span>
                        <span>{{ $t('refine.proseLengthLong') }}</span>
                      </div>
                    </div>
                    <div :class="refineExternal ? 'opacity-50' : ''">
                      <label class="text-xs text-gray-500 block mb-1">{{ $t('refine.numCtx') }}</label>
                      <select v-model.number="refineNumCtx" :disabled="refining || refineDirectPrompt !== null || refineExternal"
                        class="w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-purple-500 disabled:opacity-50">
                        <option :value="8192">8,192</option>
                        <option :value="16384">{{ $t('refine.numCtxRecommended') }}</option>
                        <option :value="32768">32,768</option>
                      </select>
                      <p v-if="refineExternal" class="mt-1 text-[10px] text-gray-500">
                        <template v-if="refineRoute.context">
                          {{ $t('refine.numCtxServer', { n: refineRoute.context.toLocaleString() }) }}
                          <template v-if="refineRoute.vision_context && refineRoute.vision_context !== refineRoute.context">
                            / {{ $t('refine.numCtxServerVision', { n: refineRoute.vision_context.toLocaleString() }) }}
                          </template>
                        </template>
                        <template v-else>{{ $t('refine.numCtxServerUnknown') }}</template>
                      </p>
                    </div>
                    <!-- WD14 tag decomposition settings -->
                    <div class="border-t border-gray-700/50 pt-3 space-y-3" :class="refineKrea && !refineWd14Hints ? 'opacity-50' : ''">
                      <p class="text-xs text-gray-500 font-semibold uppercase tracking-wide">{{ $t('refine.wd14Settings') }}</p>
                      <p v-if="refineKrea" class="text-[10px] text-gray-500 -mt-2">{{ refineWd14Hints ? $t('refine.wd14HintsAmount') : $t('refine.notUsedByKrea') }}</p>
                      <div>
                        <label class="text-xs text-gray-500 flex justify-between mb-1.5">
                          <span>{{ $t('refine.wd14CommonRatio') }}</span>
                          <span class="text-purple-400 font-mono">{{ Math.round(refineCommonRatio * 100) }}%</span>
                        </label>
                        <input v-model.number="refineCommonRatio" type="range" min="0" max="1" step="0.1"
                          :disabled="refining || refineDirectPrompt !== null || (refineKrea && !refineWd14Hints)"
                          class="w-full accent-purple-500 disabled:opacity-50" />
                        <div class="flex justify-between text-xs text-gray-600 mt-0.5">
                          <span>{{ $t('refine.wd14CommonRatioLow') }}</span><span>{{ $t('refine.wd14CommonRatioHigh') }}</span>
                        </div>
                      </div>
                      <div>
                        <label class="text-xs text-gray-500 flex justify-between mb-1.5">
                          <span>{{ $t('refine.wd14UniqueCount') }}</span>
                          <span class="text-purple-400 font-mono">{{ refineUniqueCount }}</span>
                        </label>
                        <input v-model.number="refineUniqueCount" type="range" min="5" max="40" step="5"
                          :disabled="refining || refineDirectPrompt !== null || (refineKrea && !refineWd14Hints)"
                          class="w-full accent-purple-500 disabled:opacity-50" />
                        <div class="flex justify-between text-xs text-gray-600 mt-0.5">
                          <span>5</span><span>40</span>
                        </div>
                      </div>
                    </div>
                  </div>
                </details>

                <!-- Section 3: ComfyUI -->
                <details open class="group border border-gray-800 rounded-xl overflow-hidden">
                  <summary class="px-4 py-3 bg-gray-800/40 text-xs font-semibold text-gray-400 uppercase tracking-wide cursor-pointer list-none flex items-center justify-between hover:bg-gray-800/70 transition-colors">
                    <span>{{ $t('refine.comfyAuto') }}</span>
                    <div class="flex items-center gap-2">
                      <span v-if="refineAutoSubmit" class="text-purple-400 text-xs font-normal normal-case">ON</span>
                      <span class="text-gray-600 group-open:rotate-180 transition-transform">▼</span>
                    </div>
                  </summary>
                  <div class="p-4 space-y-4">
                    <div class="flex items-center justify-between">
                      <div>
                        <p class="text-xs text-gray-300">{{ $t('refine.comfyAutoLabel') }}</p>
                        <p class="text-xs text-gray-600 mt-0.5">{{ $t('refine.comfyAutoDesc') }}</p>
                      </div>
                      <button @click="refineAutoSubmit = !refineAutoSubmit" :disabled="refining"
                        :class="refineAutoSubmit ? 'bg-purple-600' : 'bg-gray-700'"
                        class="relative w-10 h-5 rounded-full transition-colors disabled:opacity-50 flex-shrink-0 ml-4">
                        <span :class="refineAutoSubmit ? 'translate-x-5' : 'translate-x-0.5'"
                          class="absolute top-0.5 w-4 h-4 bg-white rounded-full shadow transition-transform block"></span>
                      </button>
                    </div>
                    <template v-if="refineAutoSubmit">
                      <div class="flex items-center justify-between">
                        <div>
                          <p class="text-xs text-gray-300">{{ $t('refine.batchCount') }}</p>
                          <p class="text-xs text-gray-600 mt-0.5">{{ $t('refine.batchCountDesc') }}</p>
                        </div>
                        <div class="flex items-center gap-1 bg-gray-800 border border-gray-700 rounded-lg overflow-hidden">
                          <button v-for="n in [1,2,4,8]" :key="n"
                            @click="refineBatchCount = n" :disabled="refining"
                            :class="refineBatchCount === n ? 'bg-purple-700 text-white' : 'text-gray-400 hover:bg-gray-700'"
                            class="px-2.5 py-1 text-xs transition-colors disabled:opacity-50">
                            {{ $t('refine.nImages', { n }) }}
                          </button>
                        </div>
                      </div>
                      <!-- Seed -->
                      <div class="flex items-center justify-between">
                        <div>
                          <p class="text-xs text-gray-300">{{ $t('refine.useSeedLabel') }}</p>
                          <p class="text-xs text-gray-600 mt-0.5">
                            <template v-if="refineUseSeed && refFirstImageSeed !== null">seed: {{ refFirstImageSeed }}</template>
                            <template v-else-if="refineUseSeed">{{ $t('refine.seedUnknown') }}</template>
                            <template v-else>{{ $t('refine.useSeedDesc') }}</template>
                          </p>
                        </div>
                        <button @click="refineUseSeed = !refineUseSeed" :disabled="refining"
                          :class="refineUseSeed ? 'bg-purple-600' : 'bg-gray-700'"
                          class="relative w-10 h-5 rounded-full transition-colors disabled:opacity-50 flex-shrink-0 ml-4">
                          <span :class="refineUseSeed ? 'translate-x-5' : 'translate-x-0.5'"
                            class="absolute top-0.5 w-4 h-4 bg-white rounded-full shadow transition-transform block"></span>
                        </button>
                      </div>
                      <div>
                        <label class="text-xs text-gray-500 block mb-1">{{ $t('refine.workflow') }}</label>
                        <select v-model="refineWorkflow" :disabled="refining"
                          class="w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-sm text-gray-300 focus:outline-none focus:border-purple-500 disabled:opacity-50">
                          <option value="">{{ $t('refine.workflowSelect') }}</option>
                          <option v-for="wf in workflows" :key="wf" :value="wf">{{ wf }}</option>
                        </select>
                        <p v-if="!workflows.length" class="text-xs text-yellow-500/70 mt-1">
                          {{ $t('refine.workflowHint') }}
                        </p>
                      </div>
                      <details class="group/adv">
                        <summary class="text-xs text-gray-600 cursor-pointer hover:text-gray-400 list-none flex items-center gap-1 select-none">
                          <span class="group-open/adv:rotate-90 transition-transform inline-block">▶</span>
                          {{ $t('refine.nodeIdAdvanced') }}
                        </summary>
                        <div class="mt-2 grid grid-cols-2 gap-2">
                          <div>
                            <label class="text-xs text-gray-600 block mb-1">{{ $t('refine.positiveNodeId') }}</label>
                            <input v-model="refinePosNodeId" type="text" :placeholder="$t('refine.positiveNodePlaceholder')" :disabled="refining"
                              class="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-xs text-gray-300 font-mono focus:outline-none focus:border-purple-500 disabled:opacity-50" />
                          </div>
                          <div>
                            <label class="text-xs text-gray-600 block mb-1">{{ $t('refine.negativeNodeId') }}</label>
                            <input v-model="refineNegNodeId" type="text" :placeholder="$t('refine.negativeNodePlaceholder')" :disabled="refining"
                              class="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1.5 text-xs text-gray-300 font-mono focus:outline-none focus:border-purple-500 disabled:opacity-50" />
                          </div>
                        </div>
                      </details>
                    </template>
                  </div>
                </details>

                <!-- Think accordion -->
                <div v-if="thinkText" class="border border-purple-900/40 rounded-xl overflow-hidden">
                  <button @click="thinkOpen = !thinkOpen"
                    class="w-full flex items-center justify-between px-4 py-2.5 bg-purple-900/20 text-xs text-purple-300 hover:bg-purple-900/30 transition-colors">
                    <span class="flex items-center gap-2">
                      <span>🧠</span>
                      <span>{{ $t('refine.thinkProcess') }}</span>
                      <span v-if="refinePhase === 'llm'" class="w-1.5 h-1.5 rounded-full bg-purple-400 inline-block"></span>
                    </span>
                    <span class="text-purple-600">{{ thinkOpen ? '▲' : '▼' }}</span>
                  </button>
                  <div v-show="thinkOpen" class="px-4 py-3 bg-gray-950/80 max-h-40 overflow-y-auto">
                    <p class="text-xs text-gray-500 font-mono whitespace-pre-wrap leading-relaxed">{{ thinkText }}</p>
                  </div>
                </div>

                <!-- Prompt results -->
                <div v-if="positivePrompt" class="space-y-3">
                  <div v-if="proseMissing" class="px-3 py-2 bg-yellow-900/40 border border-yellow-700/50 rounded-lg">
                    <p class="text-xs text-yellow-300">{{ $t('refine.proseMissing') }}</p>
                  </div>
                  <!-- Fan-out variant switcher -->
                  <div v-if="refineVariants.length" class="flex items-center gap-1.5 flex-wrap">
                    <span class="text-[10px] text-gray-600 uppercase tracking-wide">{{ $t('refine.variants') }}</span>
                    <button v-for="(v, i) in refineVariants" :key="i"
                      @click="applyRefineVariant(v)"
                      :class="positivePrompt === v.positive
                        ? 'bg-purple-700 text-white border-purple-500'
                        : 'bg-gray-800 text-gray-400 border-gray-700 hover:text-gray-200'"
                      class="px-2 py-0.5 rounded-md border text-[10px] font-mono transition">
                      V{{ i + 2 }} · t{{ v.temperature }}
                    </button>
                  </div>
                  <!-- Tag format toggle -->
                  <div class="flex items-center gap-1.5">
                    <span class="text-[10px] text-gray-600 uppercase tracking-wide">{{ $t('refine.tagFormatLabel') }}</span>
                    <div class="flex rounded-md overflow-hidden border border-gray-700 text-[10px]">
                      <button @click="refineTagFormat = 'underscore'"
                        :class="refineTagFormat === 'underscore' ? 'bg-purple-700 text-white' : 'bg-gray-800 text-gray-400 hover:text-gray-200'"
                        class="px-2 py-0.5 transition-colors font-mono">long_hair</button>
                      <button @click="refineTagFormat = 'space'"
                        :class="refineTagFormat === 'space' ? 'bg-purple-700 text-white' : 'bg-gray-800 text-gray-400 hover:text-gray-200'"
                        class="px-2 py-0.5 transition-colors font-mono border-l border-gray-700">long hair</button>
                    </div>
                  </div>
                  <div>
                    <div class="flex items-center justify-between mb-1.5">
                      <p class="text-xs font-semibold text-purple-400 uppercase tracking-wide">{{ $t('refine.positivePromptLabel') }}</p>
                      <button @click="copyToClipboard(fmtPrompt(positivePrompt))"
                        class="text-xs text-gray-500 hover:text-gray-200 px-2 py-0.5 bg-gray-800 hover:bg-gray-700 rounded transition-colors">{{ $t('refine.copy') }}</button>
                    </div>
                    <p class="text-xs text-gray-200 bg-gray-800/80 rounded-lg p-3 whitespace-pre-wrap break-words leading-relaxed max-h-36 overflow-y-auto">{{ viewPrompt(positivePrompt) }}</p>
                  </div>
                  <div v-if="refineInjectedLiterals.length" class="flex flex-wrap items-center gap-1.5">
                    <span class="text-[10px] text-purple-400/80 font-semibold uppercase tracking-wide">{{ $t('refine.injectedLiterals') }}</span>
                    <span v-for="(lit, i) in refineInjectedLiterals" :key="i"
                      class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-purple-900/40 border border-purple-700/40 text-purple-200/90">
                      text "{{ lit }}"
                    </span>
                  </div>
                  <div v-if="negativePromptText">
                    <div class="flex items-center justify-between mb-1.5">
                      <p class="text-xs font-semibold text-red-400 uppercase tracking-wide">{{ $t('refine.negativePromptLabel') }}</p>
                      <button @click="copyToClipboard(fmtPrompt(negativePromptText))"
                        class="text-xs text-gray-500 hover:text-gray-200 px-2 py-0.5 bg-gray-800 hover:bg-gray-700 rounded transition-colors">{{ $t('refine.copy') }}</button>
                    </div>
                    <p class="text-xs text-red-200/70 bg-gray-800/80 rounded-lg p-3 whitespace-pre-wrap break-words leading-relaxed max-h-28 overflow-y-auto">{{ fmtPrompt(negativePromptText) }}</p>
                  </div>
                  <div v-if="removedTags.length" class="bg-amber-950/20 border border-amber-800/30 rounded-lg p-3 space-y-1.5">
                    <p class="text-[10px] text-amber-400 font-semibold uppercase tracking-wide">{{ $t('refine.removedTagsLabel') }}</p>
                    <p class="text-[10px] text-amber-200/50 leading-relaxed">{{ $t('refine.removedTagsHint') }}</p>
                    <div class="flex flex-wrap gap-1">
                      <span v-for="tag in removedTags" :key="tag"
                        class="text-[10px] text-amber-300 bg-amber-900/30 border border-amber-700/40 px-1.5 py-0.5 rounded font-mono">{{ fmtPrompt(tag) }}</span>
                    </div>
                  </div>
                </div>

              </div>

              <!-- Run / Cancel button (pinned bottom of left pane) -->
              <div class="p-4 border-t border-gray-800 flex-shrink-0 space-y-2">
                <!-- ComfyUI offline warning -->
                <Transition
                  enter-active-class="transition-all duration-200"
                  enter-from-class="opacity-0 -translate-y-1"
                  enter-to-class="opacity-100 translate-y-0"
                  leave-active-class="transition-all duration-150"
                  leave-from-class="opacity-100 translate-y-0"
                  leave-to-class="opacity-0 -translate-y-1">
                  <div v-if="comfyOffline && (refineAutoSubmit || refineDirectPrompt !== null)"
                    class="bg-amber-950/60 border border-amber-700/40 rounded-xl px-3 py-2 flex items-center gap-2 text-xs text-amber-300">
                    <span class="w-1.5 h-1.5 rounded-full bg-amber-500 animate-pulse flex-shrink-0"></span>
                    <span>{{ $t('refine.comfyOfflineHint') }}</span>
                  </div>
                </Transition>
                <div class="flex gap-2">
                <button @click="runRefine" :disabled="refining || (selectedCount === 0 && refineDirectPrompt === null) || (refineAutoSubmit && !refineWorkflow)"
                  class="flex-1 py-3 rounded-xl text-sm font-semibold transition-all"
                  :class="refining
                    ? 'bg-gray-800 text-gray-400 cursor-not-allowed'
                    : (refineAutoSubmit && !refineWorkflow)
                      ? 'bg-gray-800 text-gray-500 cursor-not-allowed'
                      : refineDirectPrompt !== null
                        ? 'bg-gradient-to-r from-cyan-700 to-cyan-600 hover:from-cyan-600 hover:to-cyan-500 text-white shadow-lg shadow-cyan-900/30'
                        : 'bg-gradient-to-r from-purple-600 to-purple-500 hover:from-purple-500 hover:to-purple-400 text-white shadow-lg shadow-purple-900/30'">
                  <span v-if="!refining">
                    <template v-if="refineAutoSubmit && !refineWorkflow">{{ $t('refine.workflowRequired') }}</template>
                    <template v-else-if="refineDirectPrompt !== null">{{ $t('refine.directRunLabel') }}</template>
                    <template v-else-if="refineKrea && refineSheet">{{ $t('refine.runReread', { n: selectedCount }) }}</template>
                    <template v-else>{{ $t('refine.run', { n: selectedCount }) }}</template>
                  </span>
                  <span v-else class="flex items-center justify-center gap-2">
                    <svg class="w-3 h-3 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
                      <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
                    </svg>
                    <span v-if="refinePhase === 'llm'">{{ $t('refine.runningLlm') }}</span>
                    <span v-else-if="refinePhase === 'comfy'">{{ $t('refine.runningComfy') }}</span>
                    <span v-else>{{ $t('refine.running') }}</span>
                  </span>
                </button>
                <button v-if="refining" @click="cancelRefine"
                  class="px-4 py-3 rounded-xl text-sm font-semibold bg-red-900/60 hover:bg-red-800/80 text-red-300 hover:text-red-200 border border-red-800/60 transition-all">
                  {{ $t('admin.cancel') }}
                </button>
                </div>
              </div>
            </div>

            <!-- ── Right Pane: Reference images + Generated output ── -->
            <div class="flex-1 min-w-0 flex flex-col min-h-0 bg-gray-950/40">

              <!-- Reference images strip -->
              <div class="flex-shrink-0 p-4 border-b border-gray-800/50">
                <div class="flex items-center justify-between mb-2">
                  <p class="text-xs text-gray-600 uppercase tracking-wide">{{ $t('refine.sourceImages') }}</p>
                  <div class="flex items-center rounded-lg overflow-hidden border border-gray-700/60 text-xs">
                    <select v-model.number="randomCount" :disabled="refining"
                      class="bg-gray-800/80 text-gray-400 px-1.5 py-1 focus:outline-none cursor-pointer border-r border-gray-700/60 disabled:opacity-50">
                      <option v-for="n in [1,2,3,4,5,6]" :key="n" :value="n" :disabled="n < pinnedShas.size">{{ $t('refine.nImages', { n }) }}</option>
                    </select>
                    <button @click="randomSelect" :disabled="refining"
                      class="px-2.5 py-1 bg-gray-800/80 hover:bg-purple-900/60 text-gray-400 hover:text-purple-300 transition-colors disabled:opacity-50 whitespace-nowrap">
                      {{ $t('refine.randomSelect') }}
                    </button>
                  </div>
                </div>
                <div class="flex gap-2 overflow-x-auto pb-2">
                  <div v-for="sha256 in [...selectedIds].slice(0, 6)" :key="sha256"
                    class="relative flex-shrink-0 w-28">
                    <div class="cursor-pointer"
                      @click="togglePin(sha256)"
                      :title="pinnedShas.has(sha256) ? $t('refine.unpinTip') : $t('refine.pinTip')">
                      <img :src="`/api/thumbnails/${sha256}.webp`"
                        :class="pinnedShas.has(sha256) ? 'border-purple-500' : 'border-gray-600'"
                        class="h-28 w-28 object-cover rounded-lg border-2 transition-colors" />
                      <div :class="pinnedShas.has(sha256) ? 'bg-purple-600 text-white' : 'bg-black/50 text-gray-300'"
                        class="absolute top-1 right-1 w-6 h-6 rounded-full flex items-center justify-center text-xs transition-colors select-none">
                        📌
                      </div>
                    </div>
                    <div class="mt-1 px-0.5" :class="refineKrea && normalizedPct(sha256) === 0 ? 'opacity-40' : ''">
                      <div class="text-center text-[10px] font-mono leading-none mb-0.5 select-none flex items-center justify-center gap-1">
                        <span v-if="refineKrea && sha256 === leadSha"
                          :title="$t('refine.weightLeadTip')"
                          class="px-1 rounded bg-purple-600 text-white text-[8px] font-semibold tracking-wide">
                          {{ $t('refine.weightLead') }}
                        </span>
                        <span :class="refineKrea && normalizedPct(sha256) === 0 ? 'text-gray-500' : 'text-purple-300'">
                          {{ normalizedPct(sha256) }}%
                        </span>
                      </div>
                      <input
                        type="range" min="0" max="100" step="1"
                        :value="imageWeights.get(sha256) ?? 50"
                        :disabled="refining"
                        @input="onWeightChange(sha256, Number($event.target.value))"
                        class="w-full h-1 rounded appearance-none bg-gray-700 accent-purple-500 cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
                        :title="refineKrea ? $t('refine.weightTipKrea') : $t('refine.weightTip')"
                      />
                      <p v-if="refineKrea && normalizedPct(sha256) === 0"
                        class="text-center text-[8px] text-gray-500 leading-tight mt-0.5 select-none">
                        {{ $t('refine.weightOff') }}
                      </p>
                      <button @click="cycleImageRole(sha256)"
                        :disabled="refining"
                        :title="$t('refine.roleTip')"
                        :class="(imageRoles.get(sha256) || 'both') === 'both'
                          ? 'border-gray-700/60 text-gray-500'
                          : (imageRoles.get(sha256) === 'style'
                            ? 'border-teal-600/60 text-teal-300 bg-teal-950/40'
                            : 'border-rose-600/60 text-rose-300 bg-rose-950/40')"
                        class="mt-1 w-full py-0.5 rounded border text-[9px] transition disabled:opacity-40">
                        {{ imageRoleIcon(sha256) }} {{ $t(`refine.role_${imageRoles.get(sha256) || 'both'}`) }}
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <!-- Chat thread output -->
              <div class="flex-1 min-h-0 overflow-y-auto overflow-x-hidden p-4 space-y-4">

                <!-- Idle placeholder -->
                <div v-if="!refineStarted" class="h-full flex flex-col items-center justify-center text-center select-none py-16"
                  :class="refineDirectPrompt !== null ? 'text-cyan-800' : 'text-gray-700'">
                  <div class="text-5xl mb-3" :class="refineDirectPrompt !== null ? 'opacity-60' : 'opacity-30'">
                    {{ refineDirectPrompt !== null ? '🪞' : '🎨' }}
                  </div>
                  <p class="text-sm"
                    v-html="(refineDirectPrompt !== null ? $t('refine.idleHintBypass') : $t('refine.idleHint')).replace('\n', '<br>')"></p>
                </div>

                <!-- Block 1: LLM streaming → final prompts (appears on start, stays) -->
                <div v-if="refineStarted">
                  <!-- LLM phase progress bar with step/ETA overlay -->
                  <div v-if="refinePhase === 'llm'" class="mb-3">
                    <ProgressBar
                      :progress="refinePromptJob?.progress ?? 0"
                      :indeterminate="!refinePromptJob || refinePromptJob.progress_indeterminate"
                      :progressText="refinePhaseCode ? $t('refine.phase.' + refinePhaseCode) : $t('refine.ollamaGenerating')"
                      :eta="refinePromptJob?.eta_seconds ?? null"
                      :currentStep="refineCurrentStep"
                      :totalSteps="refineTotalSteps"
                      color="purple-gradient"
                      size="md"
                    />
                    <!-- Where the job has got to, and what is still to come. -->
                    <div class="mt-1.5">
                      <RefineSteps :steps="refineSteps" :n="refinePhaseN" :total="refinePhaseTotal" />
                    </div>
                  </div>
                  <!-- Waiting for first token (refinement circle animation) -->
                  <div v-if="refinePhase === 'llm' && !streamingText && !positivePrompt"
                    class="flex flex-col items-center justify-center py-12 select-none">
                    <div class="relative w-32 h-32 mb-6">
                      <!-- Outer ring (slow rotation) -->
                      <div class="absolute inset-2 rounded-full border-2 border-purple-500/50 animate-spin" style="animation-duration: 3s"></div>
                      <!-- Center icon -->
                      <div class="absolute inset-0 flex items-center justify-center">
                        <span class="text-3xl">🔮</span>
                      </div>
                    </div>
                    <p class="text-sm text-purple-300 animate-pulse">
                      {{ refinePromptJob?.state === 'queued' ? $t('refine.queued') : $t('refine.generatingPrompt') }}
                    </p>
                    <p class="text-xs text-gray-600 mt-1">{{ refinePhaseCode ? $t('refine.phase.' + refinePhaseCode) : $t('refine.ollamaGenerating') }}</p>
                  </div>
                  <!-- Streaming text (while generating) -->
                  <div v-if="streamingText && !positivePrompt"
                    class="relative bg-gray-900 border border-purple-900/40 rounded-xl p-4 min-h-[120px] overflow-hidden">
                    <div class="absolute top-3 right-3 flex gap-1">
                      <span class="w-1.5 h-1.5 rounded-full bg-purple-500"></span>
                    </div>
                    <p class="text-xs text-purple-400 font-semibold uppercase tracking-wide mb-2">
                      {{ $t('refine.generating') }}<span v-if="refinePhaseCode" class="text-gray-500 font-normal normal-case"> — {{ $t('refine.phase.' + refinePhaseCode) }}</span>
                    </p>
                    <p class="text-sm text-gray-200 whitespace-pre-wrap break-words leading-relaxed font-mono">{{ streamingText }}<span class="text-purple-400">▌</span></p>
                  </div>
                  <!-- WD14 tag analysis card (collapsible) — shown after generation -->
                  <details v-if="refineWd14Analysis" class="group bg-slate-950/50 border border-slate-700/40 rounded-xl overflow-hidden">
                    <summary class="px-3.5 py-2.5 flex items-center justify-between cursor-pointer list-none hover:bg-slate-800/30 transition-colors">
                      <span class="text-xs font-semibold text-slate-400 uppercase tracking-wide">{{ $t('refine.wd14AnalysisTitle') }}</span>
                      <div class="flex items-center gap-2">
                        <span class="text-[10px] text-slate-600 font-mono">
                          {{ $t('refine.wd14CommonCount', { n: refineWd14Analysis.common_selected }) }}
                        </span>
                        <span class="text-slate-600 group-open:rotate-180 transition-transform text-xs">▼</span>
                      </div>
                    </summary>
                    <div class="px-3.5 pb-3 space-y-2.5">
                      <!-- Common tags -->
                      <div v-if="refineWd14Analysis.common_tags?.length" class="space-y-1">
                        <p class="text-[10px] text-slate-500 font-semibold">{{ $t('refine.wd14CommonLabel') }} ({{ refineWd14Analysis.common_selected }}/{{ refineWd14Analysis.common_total }})</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineWd14Analysis.common_tags" :key="tag"
                            class="px-1.5 py-0.5 bg-slate-800/60 border border-slate-600/40 text-slate-300/80 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                      <!-- Per-image unique tags -->
                      <div v-for="(imgInfo, imgIdx) in refineWd14Analysis.unique_by_image" :key="imgIdx" class="space-y-1">
                        <p class="text-[10px] text-slate-500 font-semibold">{{ $t('refine.wd14UniqueLabel', { n: Number(imgIdx) + 1 }) }} ({{ imgInfo.selected_count }}/{{ imgInfo.budget }})</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in imgInfo.must" :key="'m'+tag"
                            class="px-1.5 py-0.5 bg-purple-900/40 border border-purple-700/30 text-purple-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                          <span v-for="tag in imgInfo.ref" :key="'r'+tag"
                            class="px-1.5 py-0.5 bg-gray-800/60 border border-gray-700/30 text-gray-400/80 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                    </div>
                  </details>

                  <!-- Visual Spec category tags card (emerald) — collapsible, natural + detailed styles -->
                  <details v-if="refineSubjectTags.length || refineHairTags.length || refineClothingTags.length || refinePoseTags.length || refineExpressionTags.length || refineBackgroundTags.length || refineObjectTags.length || refineLightingTags.length || refineAccessoryTags.length"
                    class="group bg-emerald-950/30 border border-emerald-800/30 rounded-xl overflow-hidden">
                    <summary class="px-3.5 py-2.5 flex items-center justify-between cursor-pointer list-none hover:bg-emerald-900/20 transition-colors">
                      <span class="text-xs font-semibold text-emerald-400 uppercase tracking-wide">{{ $t('refine.visualSpecTitle') }}</span>
                      <span class="text-emerald-700 group-open:rotate-180 transition-transform text-xs">▼</span>
                    </summary>
                    <div class="px-3.5 pb-3 space-y-2.5">
                    <!-- Row 0: Subject -->
                    <div v-if="refineSubjectTags.length" class="space-y-1">
                      <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupSubject') }}</p>
                      <div class="flex flex-wrap gap-1">
                        <span v-for="tag in refineSubjectTags" :key="tag"
                          class="px-1.5 py-0.5 bg-emerald-900/40 border border-emerald-700/30 text-emerald-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                      </div>
                    </div>
                    <!-- Row 1: Hair / Clothing / Accessories -->
                    <div class="grid grid-cols-3 gap-2">
                      <div v-if="refineHairTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupHair') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineHairTags" :key="tag"
                            class="px-1.5 py-0.5 bg-emerald-900/40 border border-emerald-700/30 text-emerald-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                      <div v-if="refineClothingTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupClothing') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineClothingTags" :key="tag"
                            class="px-1.5 py-0.5 bg-emerald-900/40 border border-emerald-700/30 text-emerald-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                      <div v-if="refineAccessoryTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupAccessory') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineAccessoryTags" :key="tag"
                            class="px-1.5 py-0.5 bg-emerald-900/40 border border-emerald-700/30 text-emerald-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                    </div>
                    <!-- Row 2: Pose / Expression -->
                    <div class="grid grid-cols-2 gap-2">
                      <div v-if="refinePoseTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupPose') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refinePoseTags" :key="tag"
                            class="px-1.5 py-0.5 bg-sky-900/40 border border-sky-700/30 text-sky-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                      <div v-if="refineExpressionTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupExpression') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineExpressionTags" :key="tag"
                            class="px-1.5 py-0.5 bg-rose-900/40 border border-rose-700/30 text-rose-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                    </div>
                    <!-- Row 3: Background / Objects / Lighting -->
                    <div class="grid grid-cols-3 gap-2">
                      <div v-if="refineBackgroundTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupBackground') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineBackgroundTags" :key="tag"
                            class="px-1.5 py-0.5 bg-teal-900/40 border border-teal-700/30 text-teal-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                      <div v-if="refineObjectTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupObject') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineObjectTags" :key="tag"
                            class="px-1.5 py-0.5 bg-teal-900/40 border border-teal-700/30 text-teal-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                      <div v-if="refineLightingTags.length" class="space-y-1">
                        <p class="text-[10px] text-emerald-400/70 font-semibold">{{ $t('refine.tagGroupLighting') }}</p>
                        <div class="flex flex-wrap gap-1">
                          <span v-for="tag in refineLightingTags" :key="tag"
                            class="px-1.5 py-0.5 bg-amber-900/40 border border-amber-700/30 text-amber-300/90 rounded-full text-[10px] font-mono">{{ tag }}</span>
                        </div>
                      </div>
                    </div>
                    </div>
                  </details>

                  <!-- Final prompts (permanent once generated) -->
                  <div v-if="positivePrompt" class="bg-gray-900 border border-purple-800/30 rounded-xl p-4 space-y-3">
                    <div class="flex items-center justify-between">
                      <div class="flex items-center gap-2">
                        <p class="text-xs text-purple-400 font-semibold uppercase tracking-wide">{{ $t('refine.positivePromptLabel') }}</p>
                        <span v-if="refineDirectPromptSource"
                          class="text-[9px] text-cyan-400 bg-cyan-900/40 border border-cyan-800/40 px-1.5 py-0.5 rounded font-mono">
                          {{ $t('refine.promptSourceBypass') }}
                        </span>
                      </div>
                      <button @click="copyToClipboard(fmtPrompt(positivePrompt))"
                        class="text-xs text-gray-500 hover:text-gray-200 px-2 py-0.5 bg-gray-800 hover:bg-gray-700 rounded transition-colors">{{ $t('refine.copy') }}</button>
                    </div>
                    <p class="text-xs text-gray-200 whitespace-pre-wrap break-words leading-relaxed">{{ viewPrompt(positivePrompt) }}</p>
                    <div v-if="negativePromptText" class="pt-2 border-t border-gray-800 space-y-1.5">
                      <div class="flex items-center justify-between">
                        <p class="text-xs text-red-400 font-semibold uppercase tracking-wide">{{ $t('refine.negativePromptLabel') }}</p>
                        <button @click="copyToClipboard(fmtPrompt(negativePromptText))"
                          class="text-xs text-gray-500 hover:text-gray-200 px-2 py-0.5 bg-gray-800 hover:bg-gray-700 rounded transition-colors">{{ $t('refine.copy') }}</button>
                      </div>
                      <p class="text-xs text-red-200/70 whitespace-pre-wrap break-words leading-relaxed">{{ fmtPrompt(negativePromptText) }}</p>
                    </div>
                    <div v-if="removedTags.length" class="pt-2 border-t border-gray-800 space-y-1.5">
                      <p class="text-xs text-amber-400 font-semibold uppercase tracking-wide">{{ $t('refine.removedTagsLabel') }}</p>
                      <p class="text-xs text-amber-200/60 leading-relaxed">{{ $t('refine.removedTagsHint') }}</p>
                      <div class="flex flex-wrap gap-1">
                        <span v-for="tag in removedTags" :key="tag"
                          class="text-[10px] text-amber-300 bg-amber-900/30 border border-amber-700/40 px-1.5 py-0.5 rounded font-mono">{{ fmtPrompt(tag) }}</span>
                      </div>
                    </div>
                  </div>
                  <!-- Scene sheet (detailed style): the prompt above was written from it.
                       Fix it by hand or in words, then write the prompt again. -->
                  <div v-if="refineKrea && refineSheet" class="bg-gray-900 border border-sky-800/40 rounded-xl overflow-hidden">
                    <div class="px-4 py-3 bg-sky-900/20 space-y-2">
                      <div class="flex items-center justify-between">
                        <p class="text-xs text-sky-300 font-semibold">🗺 {{ $t('refine.sheet.title') }}</p>
                        <button v-if="refineSheetHistory.length" @click="undoSheet" :disabled="refining"
                          class="text-[11px] text-gray-400 hover:text-gray-200 disabled:opacity-40">↶ {{ $t('refine.sheet.undo') }}</button>
                      </div>
                      <p class="text-[10px] text-gray-400">{{ $t('refine.sheet.lead') }}</p>
                      <!-- Where you are: read → fix → write again -->
                      <div class="flex items-center gap-1 text-[10px]">
                        <span class="px-2 py-0.5 rounded-full bg-sky-800/50 text-sky-200">① {{ $t('refine.sheet.stepRead') }}</span>
                        <span class="text-gray-600">→</span>
                        <span class="px-2 py-0.5 rounded-full" :class="refineSheetDirty || refineSheetInstruction.trim() ? 'bg-amber-700/60 text-amber-100' : 'bg-gray-800 text-gray-400'">② {{ $t('refine.sheet.stepFix') }}</span>
                        <span class="text-gray-600">→</span>
                        <span class="px-2 py-0.5 rounded-full bg-gray-800 text-gray-400">③ {{ $t('refine.sheet.stepWrite') }}</span>
                      </div>
                    </div>

                    <!-- What the last retake or fusion changed -->
                    <div v-if="refineSheetChanges.length" class="px-4 py-2 border-t border-sky-900/30 space-y-1">
                      <p class="text-[10px] text-gray-500">{{ $t('refine.sheet.changesLabel') }}</p>
                      <p v-for="(c, i) in refineSheetChanges" :key="i" class="text-[10px] font-mono leading-snug"
                        :class="c.startsWith('[locked') ? 'text-gray-500' : 'text-amber-200/80'">{{ c }}</p>
                    </div>

                    <!-- Two ways to fix it -->
                    <div class="flex border-t border-sky-900/30">
                      <button v-for="tab in ['hand', 'words', 'directions']" :key="tab" @click="refineSheetTab = tab"
                        class="flex-1 py-2 text-xs font-medium transition-colors"
                        :class="refineSheetTab === tab ? 'bg-sky-900/40 text-sky-100 border-b-2 border-sky-400' : 'text-gray-500 hover:text-gray-300 border-b-2 border-transparent'">
                        {{ $t('refine.sheet.tab_' + tab) }}
                      </button>
                    </div>

                    <div v-if="refineSheetTab === 'hand'" class="p-3 space-y-3">
                      <p class="text-[10px] text-gray-500">{{ $t('refine.sheet.handHint') }}</p>
                      <SceneSheetEditor v-model="refineSheet" v-model:locked="refineSheetLocked" :disabled="refining" />
                      <!-- Follows the scroll, so it is in reach wherever the edit was made -->
                      <div class="sticky bottom-0 -mx-3 -mb-3 px-3 py-3 bg-gray-900/95 border-t border-sky-900/40 backdrop-blur">
                      <button @click="rewriteFromSheet" :disabled="refining"
                        class="w-full py-2 rounded-lg text-xs font-semibold transition-colors disabled:opacity-50"
                        :class="refineSheetDirty ? 'bg-sky-600 hover:bg-sky-500 text-white' : 'bg-sky-900/50 border border-sky-700/50 text-sky-200 hover:bg-sky-800/60'">
                        ✍️ {{ $t('refine.sheet.rewrite') }}
                        <span v-if="refineSheetDirty" class="ml-1 text-[10px] font-normal opacity-90">· {{ $t('refine.sheet.unsaved') }}</span>
                      </button>
                      </div>
                    </div>

                    <div v-else-if="refineSheetTab === 'directions'" class="p-3 space-y-3">
                      <p class="text-[10px] text-gray-500">{{ $t('refine.sheet.directionsHint') }}</p>
                      <div class="flex flex-wrap gap-1.5">
                        <label v-for="k in DIRECTION_KINDS" :key="k"
                          class="flex items-center gap-1 px-2 py-1 rounded-lg border text-[11px] cursor-pointer"
                          :class="refineDirectionKinds.includes(k) ? 'border-amber-600/60 bg-amber-900/30 text-amber-100' : 'border-gray-700 text-gray-500'">
                          <input type="checkbox" class="accent-amber-500" :value="k" v-model="refineDirectionKinds" :disabled="refineDirecting" />
                          {{ $t('refine.sheet.direction_' + k) }}
                        </label>
                      </div>
                      <button @click="proposeDirections(refineDirectionKinds)"
                        :disabled="refining || refineDirecting || !refineDirectionKinds.length"
                        class="w-full py-2 rounded-lg text-xs font-semibold bg-amber-600 hover:bg-amber-500 text-white disabled:opacity-40 disabled:bg-gray-800 disabled:text-gray-400 transition-colors">
                        <template v-if="refineDirecting">⏳ {{ $t('refine.sheet.proposing', { kind: refineDirectingKind ? $t('refine.sheet.direction_' + refineDirectingKind) : '' }) }}</template>
                        <template v-else>🎬 {{ $t('refine.sheet.proposeDirections') }}</template>
                      </button>
                      <p v-if="refineDirectionsError" class="text-[11px] text-red-400 break-all">{{ refineDirectionsError }}</p>
                      <div v-for="card in refineDirections" :key="card.kind"
                        class="rounded-lg border p-3 space-y-2 transition-opacity"
                        :class="[card.failed ? 'border-red-900/50 bg-red-950/20' : 'border-amber-800/40 bg-amber-950/10', directionStale(card) ? 'opacity-50' : '']">
                        <div class="flex items-center gap-2">
                          <span class="text-[10px] px-1.5 py-0.5 rounded bg-amber-900/50 text-amber-200 whitespace-nowrap">{{ $t('refine.sheet.direction_' + card.kind) }}</span>
                          <span class="text-xs font-semibold text-gray-100 truncate">{{ card.title || '' }}</span>
                        </div>
                        <p v-if="card.direction" class="text-[11px] text-gray-300 leading-snug">{{ card.direction }}</p>
                        <p v-if="card.failed" class="text-[11px] text-red-300">{{ $t('refine.sheet.directionFailed', { reason: card.reason }) }}</p>
                        <template v-else>
                          <p v-for="(c, i) in card.changed" :key="'c' + i" class="text-[10px] font-mono leading-snug text-amber-200/80">{{ c }}</p>
                          <p v-if="!card.changed.length" class="text-[10px] text-gray-500">{{ $t('refine.sheet.directionNoChange') }}</p>
                          <p v-if="card.outside.length" class="text-[10px] text-gray-500">{{ $t('refine.sheet.directionOutside', { list: card.outside.join(', ') }) }}</p>
                          <p v-if="card.refused.length" class="text-[10px] text-gray-500">🔒 {{ card.refused.join(', ') }}</p>
                        </template>
                        <p v-if="directionStale(card)" class="text-[10px] text-gray-500">{{ $t('refine.sheet.directionStale') }}</p>
                        <div class="flex gap-2">
                          <button v-if="!card.failed" @click="takeDirection(card)"
                            :disabled="refining || refineDirecting || directionStale(card) || !card.changed.length"
                            class="flex-1 py-1.5 rounded-lg text-xs font-semibold bg-sky-600 hover:bg-sky-500 text-white disabled:opacity-40 disabled:bg-gray-800 disabled:text-gray-400 transition-colors">
                            ✍️ {{ $t('refine.sheet.takeDirection') }}
                          </button>
                          <button @click="proposeDirections([card.kind])" :disabled="refining || refineDirecting"
                            class="px-3 py-1.5 rounded-lg text-xs bg-gray-800 hover:bg-gray-700 text-gray-300 disabled:opacity-40 transition-colors">
                            🎲 {{ $t('refine.sheet.againDirection') }}
                          </button>
                        </div>
                      </div>
                    </div>

                    <div v-else class="p-3 space-y-2">
                      <p class="text-[10px] text-gray-500">{{ $t('refine.sheet.wordsHint') }}</p>
                      <textarea v-model="refineSheetInstruction" :disabled="refining" rows="2"
                        @keydown.enter.ctrl.prevent="retakeSheet" @keydown.enter.meta.prevent="retakeSheet"
                        :placeholder="$t('refine.sheet.retakePlaceholder')"
                        class="w-full bg-gray-800 border border-gray-700 rounded-lg px-3 py-2 text-xs text-gray-200 focus:outline-none focus:border-sky-500 resize-y" />
                      <p v-if="refineSheetLocked.length" class="text-[10px] text-gray-500">
                        🔒 {{ $t('refine.sheet.lockedNow', { list: refineSheetLocked.map(sheetPathLabel).join('、') }) }}
                      </p>
                      <button @click="retakeSheet" :disabled="refining || !refineSheetInstruction.trim()"
                        class="w-full py-2 rounded-lg text-xs font-semibold bg-sky-600 hover:bg-sky-500 text-white disabled:opacity-40 disabled:bg-gray-800 disabled:text-gray-400 transition-colors">
                        💬 {{ $t('refine.sheet.retake') }}
                      </button>
                    </div>
                  </div>

                  <!-- Done without ComfyUI -->
                  <div v-if="refinePhase === 'done' && positivePrompt && !refineAutoSubmit"
                    class="text-center py-2">
                    <p class="text-xs text-green-500">{{ $t('refine.done') }}</p>
                  </div>
                </div>

                <!-- Block 2: ComfyUI progress (appears when comfy starts, stays) -->
                <div v-if="refineStarted && (refinePhase === 'comfy' || comfyGeneratedImages.length)" class="space-y-3">
                  <!-- Progress bar (only while generating) -->
                  <div v-if="refinePhase === 'comfy'" class="bg-gray-900/60 border border-blue-900/30 rounded-xl p-4 space-y-3">
                    <p class="text-xs text-blue-400 font-semibold uppercase tracking-wide flex items-center gap-2">
                      <span class="w-1.5 h-1.5 rounded-full bg-blue-400 animate-pulse inline-block"></span>
                      {{ $t('refine.comfyGenerating') }}
                      <span v-if="refineDirectPromptSource"
                        class="text-[9px] text-cyan-400 bg-cyan-900/40 border border-cyan-800/40 px-1.5 py-0.5 rounded font-mono normal-case font-normal">
                        {{ $t('refine.promptSourceBypass') }}
                      </span>
                      <span v-if="refineGenJob && jobProgress(refineGenJob, { t, te })" class="text-gray-500 font-normal font-mono normal-case">
                        ({{ jobProgress(refineGenJob, { t, te }) }})
                      </span>
                    </p>
                    <ProgressBar
                      :progress="(refineGenJob?.progress_indeterminate || (!refineGenJob && comfyProgress.max === 0))
                        ? 0
                        : (refineGenJob
                            ? Math.max(5, refineGenJob.progress * 100) / 100
                            : comfyProgress.value / comfyProgress.max)"
                      :indeterminate="refineGenJob?.progress_indeterminate || (!refineGenJob && comfyProgress.max === 0)"
                      color="purple-gradient"
                      size="md"
                    />
                  </div>
                  <!-- Generated images (accumulate as they arrive) -->
                  <div v-for="sha256 in comfyGeneratedImages" :key="sha256"
                    class="relative group rounded-xl overflow-hidden border border-gray-700/40">
                    <img :src="`/api/originals/${sha256}`" class="w-full max-h-[70vh] object-contain block" :alt="sha256"
                      @error="e => retryImageLoad(e, sha256)" />
                    <div class="absolute inset-0 bg-black/0 group-hover:bg-black/40 transition-colors flex items-end justify-end p-3 opacity-0 group-hover:opacity-100">
                      <button @click="copyToClipboard(fmtPrompt(positivePrompt))"
                        class="px-2 py-1 bg-gray-900/90 text-xs text-gray-200 rounded hover:bg-gray-800 transition-colors">
                        {{ $t('refine.copyPrompt') }}
                      </button>
                    </div>
                    <div class="absolute top-2 right-2 px-1.5 py-0.5 bg-green-600/80 rounded text-xs text-white font-medium pointer-events-none">
                      {{ $t('refine.saved') }}
                    </div>
                  </div>
                  <!-- Final count -->
                  <div v-if="refinePhase === 'done' && comfyGeneratedImages.length" class="text-center py-1">
                    <p class="text-xs text-green-400">{{ $t('refine.comfyDone', { n: comfyGeneratedImages.length }) }}</p>
                  </div>
                  <!-- New job: start a refinement with a different image set while generation is already submitted (comfy / done) -->
                  <div v-if="refinePhase === 'comfy' || refinePhase === 'done'" class="flex justify-end pt-1">
                    <button @click="startNewRefineJob"
                      class="px-3 py-1.5 text-xs font-medium rounded-lg bg-indigo-900/60 hover:bg-indigo-800/80 text-indigo-300 hover:text-white border border-indigo-700/40 transition-colors">
                      {{ $t('refine.newJob') }}
                    </button>
                  </div>
                </div>

                <!-- Error message. Outside the ComfyUI block on purpose: a run that
                     fails before queuing ends in phase 'done' with no images, and
                     while this lived inside that block its gate was never true, so
                     the message was unreachable exactly when it mattered. -->
                <div v-if="refineStarted && refineErrorMsg"
                  class="px-3 py-2 bg-red-900/40 border border-red-700/50 rounded-lg">
                  <p class="text-xs text-red-300 break-all">⚠ {{ refineErrorMsg }}</p>
                </div>

              </div>
            </div>

          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Instruction Modal ── -->
    <Teleport to="body">
      <div v-if="showInstructionModal" class="fixed inset-0 z-[var(--z-modal)] bg-black/80 flex items-center justify-center p-4"
        @mousedown.self="showInstructionModal = false">
        <div class="bg-gray-900 border border-gray-700 rounded-2xl w-full max-w-lg shadow-2xl flex flex-col gap-3 p-5">
          <div class="flex items-center justify-between">
            <p class="text-sm font-semibold text-gray-200">{{ $t('refine.extraHint') }}</p>
            <button @click="showInstructionModal = false" class="text-gray-500 hover:text-gray-200 text-lg leading-none">✕</button>
          </div>
          <textarea v-model="refineInstruction" rows="8" autofocus
            :placeholder="$t('refine.extraPlaceholder')"
            class="w-full bg-gray-800 border border-gray-700 rounded-xl px-3 py-2.5 text-sm text-gray-100 placeholder-gray-500 focus:outline-none focus:border-purple-500 resize-none leading-relaxed">
          </textarea>
          <div class="flex justify-end gap-2">
            <button @click="refineInstruction = ''; showInstructionModal = false"
              class="px-4 py-2 text-xs text-gray-400 hover:text-gray-200 bg-gray-800 hover:bg-gray-700 rounded-lg transition-colors">{{ $t('refine.instructionClear') }}</button>
            <button @click="showInstructionModal = false"
              class="px-5 py-2 text-xs font-semibold text-white bg-purple-600 hover:bg-purple-500 rounded-lg transition-colors">OK</button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Admin Modal ── -->
    <AdminModal
      v-if="adminMounted"
      v-model:show="showAdmin"
      :pipeline-state="pipelineState"
      :scan-state="scanState"
      :jobs="allJobs"
      :selected-count="selectedIds.size"
      :selected-ids="selectedIds"
      @toast="showToast($event.msg, $event.type)"
      @trigger-pipeline="triggerPipeline($event)"
      @cancel-pipeline="cancelPipeline"
      @cancel-job="cancelJob($event)"
      @trigger-refresh-metadata="triggerRefreshMetadata"
      @trigger-full-scan="triggerFullScan"
      @reload-workflows="list => { workflows.value = list }"
    />

    <!-- ── Image Detail Modal ── -->
    <Teleport to="body">
      <!-- ── Lightbox ── -->
      <Teleport to="body">
        <div v-if="showLightbox && selected"
          ref="lbContainerRef"
          class="fixed inset-0 z-[var(--z-gallery-zoom)] bg-black flex items-center justify-center overflow-hidden select-none"
          :style="{ cursor: lbDragging ? 'grabbing' : 'grab' }"
          @wheel.prevent="lbOnWheel"
          @mousedown="lbOnMousedown"
          @mousemove="lbOnMousemove"
          @mouseup="lbOnMouseup"
          @mouseleave="lbOnMouseup"
          @dblclick="lbReset"
          @keydown="lbOnKey"
          tabindex="0">

          <!-- Image -->
          <img ref="lbImageRef" :src="`/api/originals/${selected.sha256}`"
            class="max-w-none pointer-events-none"
            draggable="false"
            @load="e => { _markImgReady(); lbFitZoom(e.target) }"
            @error="_markImgReady"
            :style="`transform: translate(${lbPanX}px, ${lbPanY}px) scale(${lbZoom}); transform-origin: center; transition: ${lbDragging ? 'none' : 'transform 0.08s ease-out'}`" />

          <!-- Prev/Next in lightbox -->
          <button v-if="selectedIndex > 0" @click.stop="prevImage"
            class="absolute left-4 top-1/2 -translate-y-1/2 w-12 h-12 flex items-center justify-center bg-black/60 hover:bg-black/80 text-white rounded-full text-2xl transition-colors pointer-events-auto"
            @mousedown.stop @dblclick.stop>‹</button>
          <button v-if="selectedIndex >= 0 && (selectedIndex < images.length - 1 || hasMore)" @click.stop="nextImage"
            class="absolute right-4 top-1/2 -translate-y-1/2 w-12 h-12 flex items-center justify-center bg-black/60 hover:bg-black/80 text-white rounded-full text-2xl transition-colors pointer-events-auto"
            @mousedown.stop @dblclick.stop>{{ loading && selectedIndex === images.length - 1 ? '…' : '›' }}</button>

          <!-- Controls top-right -->
          <div class="absolute top-4 right-4 flex items-center gap-2 pointer-events-auto" @mousedown.stop @dblclick.stop>
            <div class="flex items-center gap-0.5 bg-black/70 backdrop-blur-sm rounded-xl px-1 py-1">
              <button @click="lbZoom = Math.max(0.1, lbZoom / 1.2)"
                class="w-8 h-8 flex items-center justify-center text-white hover:bg-white/20 rounded-lg transition-colors text-xl leading-none">−</button>
              <span class="text-white text-xs font-mono w-14 text-center tabular-nums">{{ Math.round(lbZoom * 100) }}%</span>
              <button @click="lbZoom = Math.min(10, lbZoom * 1.2)"
                class="w-8 h-8 flex items-center justify-center text-white hover:bg-white/20 rounded-lg transition-colors text-xl leading-none">+</button>
              <div class="w-px h-5 bg-white/20 mx-1"></div>
              <button @click="lbReset"
                class="px-2.5 h-8 flex items-center text-xs text-gray-300 hover:bg-white/20 rounded-lg transition-colors">{{ $t('detail.lbReset') }}</button>
            </div>
            <button @click="closeLightbox"
              class="w-9 h-9 flex items-center justify-center bg-black/70 backdrop-blur-sm text-white hover:bg-white/20 rounded-xl transition-colors text-lg">✕</button>
          </div>

          <!-- Filename bottom-center -->
          <div class="absolute bottom-4 left-1/2 -translate-x-1/2 bg-black/70 backdrop-blur-sm px-3 py-1.5 rounded-xl pointer-events-none">
            <p class="text-white text-xs truncate max-w-xs text-center">{{ selected.name }}</p>
          </div>

          <!-- Hint bottom-right -->
          <div class="absolute bottom-4 right-4 text-gray-500 text-xs text-right leading-5 pointer-events-none">
            <p>{{ $t('detail.graphWheelZoom') }}</p>
            <p>{{ $t('detail.graphDragPan') }}</p>
            <p>{{ $t('detail.graphDblReset') }}</p>
            <p>{{ $t('detail.graphEscClose') }}</p>
          </div>
        </div>
      </Teleport>

      <!-- AI Reset confirmation dialog -->
      <div v-if="showAiResetConfirm" class="fixed inset-0 z-[var(--z-modal)] bg-black/70 flex items-center justify-center p-4" @click.self="showAiResetConfirm = false">
        <div class="bg-gray-900 border border-gray-700 rounded-xl p-6 max-w-sm w-full shadow-2xl">
          <p class="text-sm text-gray-200 mb-5">{{ $t('detail.aiResetConfirmMsg') }}</p>
          <div class="flex gap-3 justify-end">
            <button @click="showAiResetConfirm = false"
              class="px-4 py-1.5 text-sm text-gray-400 hover:text-gray-200 transition-colors">{{ $t('detail.aiResetConfirmCancel') }}</button>
            <button @click="() => { showAiResetConfirm = false; resetAI([selected.sha256]) }"
              class="px-4 py-1.5 text-sm bg-red-700 hover:bg-red-600 text-white rounded-lg transition-colors">{{ $t('detail.aiResetConfirmOk') }}</button>
          </div>
        </div>
      </div>

      <div v-if="selected" class="fixed inset-0 z-[var(--z-gallery)] bg-black/85 flex items-center justify-center p-4"
        @click.self="selected = null"
        @keydown.left.prevent="prevImage" @keydown.right.prevent="nextImage" @keydown.escape="selected = null"
        tabindex="-1">

        <!-- Prev button -->
        <button v-if="selectedIndex > 0" @click.stop="prevImage"
          class="absolute left-4 top-1/2 -translate-y-1/2 z-10 w-12 h-12 flex items-center justify-center bg-black/60 hover:bg-black/80 text-white rounded-full text-2xl transition-colors">‹</button>
        <!-- Next button -->
        <button v-if="selectedIndex >= 0 && (selectedIndex < images.length - 1 || hasMore)" @click.stop="nextImage"
          class="absolute right-4 top-1/2 -translate-y-1/2 z-10 w-12 h-12 flex items-center justify-center bg-black/60 hover:bg-black/80 text-white rounded-full text-2xl transition-colors">{{ loading && selectedIndex === images.length - 1 ? '…' : '›' }}</button>

        <div class="bg-gray-900 rounded-xl max-w-5xl w-full max-h-[92vh] flex flex-col shadow-2xl">
          <div class="flex gap-4 p-4 flex-1 min-h-0">
            <div class="flex-shrink-0">
              <img :src="`/api/originals/${selected.sha256}`"
                class="max-w-xs max-h-[80vh] object-contain rounded-lg cursor-zoom-in hover:opacity-90 transition-opacity"
                @click="openLightbox"
                @load="() => { if (!showLightbox) _markImgReady() }"
                @error="() => { if (!showLightbox) _markImgReady() }"
                :title="$t('detail.fullscreen')" />
              <!-- Color palette swatches -->
              <div v-if="selected.palette_hex?.length" class="mt-2 flex gap-1.5 justify-center">
                <button
                  v-for="hex in selected.palette_hex"
                  :key="hex"
                  @click="searchByPaletteColor(hex)"
                  :title="`${$t('detail.searchByColor')}: ${hex}`"
                  :style="`background: ${hex}`"
                  class="w-7 h-7 rounded-full border-2 border-gray-700 hover:border-white hover:scale-110 transition-all shadow-md cursor-pointer focus:outline-none focus:ring-2 focus:ring-white/50" />
              </div>
            </div>
            <div class="flex-1 min-w-0 flex flex-col min-h-0 gap-3">
              <div class="flex items-start justify-between gap-2">
                <h2 class="font-medium text-gray-200 truncate text-sm">{{ selected.name }}</h2>
                <button @click="selected = null" class="text-gray-500 hover:text-gray-300 text-lg leading-none flex-shrink-0">✕</button>
              </div>

              <!-- Star rating -->
              <div class="flex items-center gap-0.5">
                <button v-for="n in 5" :key="n" @click="setImageRating(selected, n)"
                  class="text-2xl leading-none transition-colors"
                  :class="selected.star_rating >= n ? 'text-yellow-400' : 'text-gray-700 hover:text-yellow-400/60'">★</button>
                <span v-if="selected.star_rating" class="text-xs text-gray-500 ml-2">★{{ selected.star_rating }}</span>
              </div>

              <!-- Muse cast + secret diary -->
              <div
                v-if="selected.character_id || selected.partner_character_id"
                class="flex flex-wrap items-center gap-1.5"
              >
                <span class="text-[10px] text-gray-500 uppercase tracking-wide">{{ $t('detail.starring') }}</span>
                <button
                  v-if="selected.character_id"
                  type="button"
                  class="px-2 py-0.5 rounded-full bg-pink-900/40 text-pink-200 hover:bg-pink-800/60 text-xs"
                  @click="openPhotoCharacter(selected.character_id)"
                >{{ selected.character_name || $t('detail.starringLead') }}</button>
                <button
                  v-if="museDiaryFor(selected.character_id, selected.sha256)"
                  type="button"
                  class="text-pink-400/80 hover:text-pink-300 underline text-[11px]"
                  @click="openMuseDiaryLink(selected, selected.character_id)"
                >📖 {{ $t('detail.creationDiaryLink') }}</button>
                <button
                  v-if="selected.partner_character_id"
                  type="button"
                  class="px-2 py-0.5 rounded-full bg-violet-900/40 text-violet-200 hover:bg-violet-800/60 text-xs"
                  @click="openPhotoCharacter(selected.partner_character_id)"
                >{{ selected.partner_character_name || $t('detail.starringPartner') }}</button>
                <button
                  v-if="museDiaryFor(selected.partner_character_id, selected.sha256)"
                  type="button"
                  class="text-violet-400/80 hover:text-violet-300 underline text-[11px]"
                  @click="openMuseDiaryLink(selected, selected.partner_character_id)"
                >📖 {{ $t('detail.creationDiaryLink') }}</button>
              </div>

              <!-- Category badges -->
              <div class="flex flex-wrap gap-1">
                <span v-if="selected.batch_category === 'AI'"
                  class="px-1.5 py-0.5 bg-teal-600/80 rounded text-xs text-white leading-none">AI</span>
                <span v-if="selected.batch_category === 'NR'"
                  class="px-1.5 py-0.5 bg-gray-500/80 rounded text-xs text-white leading-none">NR</span>
                <span v-if="selected.embedding_status === 'done'"
                  class="px-1.5 py-0.5 bg-purple-600/80 rounded text-xs text-white leading-none">WD14</span>
              </div>

              <!-- Similar search buttons -->
              <div class="flex flex-wrap gap-2">
                <a :href="`/api/download/${selected.sha256}`"
                  download
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-gray-800/60 hover:bg-gray-700/70 border border-gray-700/50 text-gray-300 hover:text-gray-100 rounded-lg text-xs transition-colors">
                  ⬇ {{ $t('detail.download') }}
                </a>
                <button
                  @click="openRefineFromDetail(selected)"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-amber-900/50 hover:bg-amber-800/70 border border-amber-700/50 text-amber-300 hover:text-amber-100 rounded-lg text-xs transition-colors">
                  ✨ {{ $t('detail.refineFromThis') }}
                </button>
                <!-- Making a video from this picture belongs with the other
                     "make something from this" actions, not pinned beside the
                     close button where it crowded the title row. -->
                <button
                  type="button"
                  @click="makeVideoFrom(selected.sha256)"
                  :title="$t('video.make')"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-rose-900/50 hover:bg-rose-800/70 border border-rose-700/50 text-rose-300 hover:text-rose-100 rounded-lg text-xs transition-colors">
                  🎬 {{ $t('video.makeShort') }}
                </button>
                <button
                  v-if="selected.positive_prompt"
                  @click="handleSendToRefineDirect({ shas: [selected.sha256], directPrompt: selected.positive_prompt, directNegativePrompt: selected.negative_prompt || '', source: 'detail' })"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-cyan-900/50 hover:bg-cyan-800/70 border border-cyan-700/50 text-cyan-300 hover:text-cyan-100 rounded-lg text-xs transition-colors">
                  🎨 {{ $t('detail.generateFromPrompt') }}
                </button>
                <button
                  v-if="selected.embedding_status === 'done'"
                  @click="findSimilar(selected)"
                  :disabled="similarLoading || colorSimilarLoading"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-900/50 hover:bg-indigo-800/70 border border-indigo-700/50 text-indigo-300 hover:text-indigo-100 rounded-lg text-xs transition-colors disabled:opacity-50">
                  <svg v-if="similarLoading" class="w-3 h-3 animate-spin" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
                  </svg>
                  <span v-else>🔍</span>
                  {{ $t('detail.findSimilar') }}
                </button>
                <button
                  v-if="selected.dominant_hues?.length"
                  @click="findSimilarColor(selected)"
                  :disabled="similarLoading || colorSimilarLoading"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-pink-900/40 hover:bg-pink-800/60 border border-pink-700/40 text-pink-300 hover:text-pink-100 rounded-lg text-xs transition-colors disabled:opacity-50"
                  :title="$t('detail.findSimilarColorTitle')">
                  <svg v-if="colorSimilarLoading" class="w-3 h-3 animate-spin" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
                  </svg>
                  <span v-else>🎨</span>
                  {{ $t('detail.findSimilarColor') }}
                </button>
                <button
                  v-if="selected.embedding_status === 'done'"
                  @click="openSimilarityGraph(selected)"
                  :disabled="graphLoading"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-violet-900/40 hover:bg-violet-800/60 border border-violet-700/40 text-violet-300 hover:text-violet-100 rounded-lg text-xs transition-colors disabled:opacity-50">
                  <svg v-if="graphLoading" class="w-3 h-3 animate-spin" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
                  </svg>
                  <span v-else>◎</span>
                  {{ $t('detail.showGraph') }}
                </button>
                <p v-if="selected.embedding_status !== 'done' && !selected.dominant_hues?.length"
                  class="text-xs text-gray-700">{{ $t('detail.aiPendingHint') }}</p>
              </div>

              <!-- Scrollable body -->
              <div class="flex-1 overflow-y-auto min-h-0 space-y-3 pr-1">

              <div v-if="selected.positive_prompt">
                <div class="flex items-center justify-between mb-1">
                  <div class="flex items-center gap-1.5">
                    <p class="text-xs font-semibold text-purple-400 uppercase tracking-wide">{{ $t('detail.sectionPrompt') }}</p>
                    <span v-if="selected.extraction?.method"
                      :class="{
                        'bg-green-900/60 text-green-300 border-green-700/50':  selected.extraction.method === 'a1111',
                        'bg-blue-900/60  text-blue-300  border-blue-700/50':   selected.extraction.method === 'ksampler_trace',
                        'bg-yellow-900/60 text-yellow-300 border-yellow-700/50': selected.extraction.method === 'direct_search',
                        'bg-orange-900/60 text-orange-300 border-orange-700/50': selected.extraction.method === 'longest_text',
                        'bg-red-900/60   text-red-300    border-red-700/50':   selected.extraction.method === 'failed',
                        'bg-gray-800     text-gray-400   border-gray-600/50':  !['a1111','ksampler_trace','direct_search','longest_text','failed'].includes(selected.extraction.method),
                      }"
                      class="px-1.5 py-0.5 rounded text-[10px] font-mono border leading-none"
                      :title="selected.extraction.warnings?.join('\n') || ''">
                      {{ selected.extraction.method }}
                    </span>
                    <span v-if="selected.extraction?.confidence === 'low'"
                      class="px-1.5 py-0.5 rounded text-[10px] border bg-yellow-900/40 text-yellow-400 border-yellow-700/40 leading-none"
                      :title="$t('detail.alignmentLowConf')">⚠</span>
                  </div>
                  <button @click="copyToClipboard(selected.positive_prompt)" class="text-xs text-gray-500 hover:text-gray-300">{{ $t('detail.copy') }}</button>
                </div>
                <p class="text-xs text-gray-300 whitespace-pre-wrap break-words bg-gray-800 rounded-lg p-2.5 leading-relaxed max-h-40 overflow-y-auto">{{ selected.positive_prompt }}</p>
              </div>

              <div v-if="selected.negative_prompt">
                <div class="flex items-center justify-between mb-1">
                  <p class="text-xs font-semibold text-red-400 uppercase tracking-wide">{{ $t('refine.negativeLabel') }}</p>
                  <button @click="copyToClipboard(selected.negative_prompt)" class="text-xs text-gray-500 hover:text-gray-300">{{ $t('detail.copy') }}</button>
                </div>
                <p class="text-xs text-gray-300 whitespace-pre-wrap break-words bg-gray-800 rounded-lg p-2.5 leading-relaxed max-h-32 overflow-y-auto">{{ selected.negative_prompt }}</p>
              </div>

              <!-- WD14 auto-tags -->
              <div v-if="selected.wd14_tags?.length">
                <div class="flex items-center justify-between mb-1">
                  <p class="text-xs font-semibold text-teal-400 uppercase tracking-wide">{{ $t('detail.sectionWd14') }}</p>
                  <div class="flex items-center gap-2">
                    <button @click="copyWd14Tags"
                      class="text-xs text-gray-500 hover:text-teal-400 transition-colors">{{ wd14Copied ? '✓ Copied' : 'Copy' }}</button>
                    <button @click="showAiResetConfirm = true" class="text-xs text-gray-500 hover:text-red-400 transition-colors">{{ $t('detail.aiReset') }}</button>
                  </div>
                </div>
                <div class="flex flex-wrap gap-1">
                  <span v-for="tag in selected.wd14_tags" :key="tag"
                    class="px-1.5 py-0.5 bg-teal-900/50 text-teal-300 rounded text-xs cursor-pointer hover:bg-teal-700/50"
                    @click="() => { selected=null; tagsFilter[tag]='include'; fetchImages(true) }">{{ tag }}</span>
                </div>
              </div>
              <div v-else-if="selected.embedding_status === 'done'" class="text-xs text-gray-600">
                {{ $t('detail.aiDoneNoTags') }}
              </div>

              <!-- Prompt Alignment -->
              <div v-if="selected.positive_prompt && selected.wd14_tags?.length">
                <div class="flex items-center justify-between mb-1">
                  <p class="text-xs font-semibold text-orange-400 uppercase tracking-wide">{{ $t('detail.sectionAlignment') }}</p>
                  <button
                    @click="triggerAlignmentEvaluate(selected.sha256)"
                    :disabled="alignmentEvaluating.has(selected.sha256)"
                    :class="alignmentEvaluating.has(selected.sha256)
                      ? 'text-xs text-orange-400 animate-pulse cursor-not-allowed'
                      : 'text-xs text-gray-500 hover:text-orange-400 transition-colors'">
                    {{ alignmentEvaluating.has(selected.sha256)
                      ? $t('detail.alignmentEvaluating')
                      : alignmentCache.get(selected.sha256) ? $t('detail.alignmentReevaluate') : $t('detail.alignmentEvaluate') }}
                  </button>
                </div>
                <div v-if="alignmentCache.get(selected.sha256) && alignmentCache.get(selected.sha256).status !== 'skipped'" class="space-y-1.5">
                  <div class="flex items-center gap-2">
                    <span class="text-2xl font-bold"
                      :class="alignmentCache.get(selected.sha256).score >= 0.7 ? 'text-green-400'
                             : alignmentCache.get(selected.sha256).score >= 0.4 ? 'text-yellow-400'
                             : 'text-red-400'">
                      {{ Math.round(alignmentCache.get(selected.sha256).score * 100) }}%
                    </span>
                    <span class="text-xs text-gray-500">{{ $t('detail.embeddingSimilarity') }}</span>
                  </div>
                  <p v-if="alignmentCache.get(selected.sha256).summary_i18n?.[locale] || alignmentCache.get(selected.sha256).summary"
                    class="text-xs text-gray-300 bg-gray-800 rounded-lg p-2 leading-relaxed">
                    {{ alignmentCache.get(selected.sha256).summary_i18n?.[locale] || alignmentCache.get(selected.sha256).summary }}
                    <span v-if="!alignmentCache.get(selected.sha256).summary_i18n?.[locale] && locale !== 'ja'"
                      class="ml-1 text-yellow-600/70 font-mono text-[10px]">(JA)</span>
                  </p>
                  <div v-if="(alignmentCache.get(selected.sha256).matched_elements_i18n?.[locale] || alignmentCache.get(selected.sha256).matched_elements)?.length" class="flex flex-wrap gap-1">
                    <span class="text-xs text-gray-500 self-center">
                      {{ $t('detail.alignmentMatched') }}
                      <span v-if="!alignmentCache.get(selected.sha256).matched_elements_i18n?.[locale] && locale !== 'ja'"
                        class="text-yellow-600/70 font-mono text-[10px]">(JA)</span>
                    </span>
                    <span v-for="el in (alignmentCache.get(selected.sha256).matched_elements_i18n?.[locale] || alignmentCache.get(selected.sha256).matched_elements)" :key="el"
                      class="px-1.5 py-0.5 bg-green-900/40 text-green-300 rounded text-xs">{{ el }}</span>
                  </div>
                  <div v-if="(alignmentCache.get(selected.sha256).unmatched_elements_i18n?.[locale] || alignmentCache.get(selected.sha256).unmatched_elements)?.length" class="flex flex-wrap gap-1">
                    <span class="text-xs text-gray-500 self-center">
                      {{ $t('detail.alignmentMissed') }}
                      <span v-if="!alignmentCache.get(selected.sha256).unmatched_elements_i18n?.[locale] && locale !== 'ja'"
                        class="text-yellow-600/70 font-mono text-[10px]">(JA)</span>
                    </span>
                    <span v-for="el in (alignmentCache.get(selected.sha256).unmatched_elements_i18n?.[locale] || alignmentCache.get(selected.sha256).unmatched_elements)" :key="el"
                      class="px-1.5 py-0.5 bg-red-900/40 text-red-300 rounded text-xs">{{ el }}</span>
                  </div>
                  <p class="text-xs text-gray-600">
                    {{ $t('detail.alignmentEvaluatedAt') }}: {{ new Date(alignmentCache.get(selected.sha256).evaluated_at).toLocaleString() }}
                  </p>
                </div>
                <p v-else-if="!alignmentCache.get(selected.sha256)" class="text-xs text-gray-600">{{ $t('detail.alignmentNone') }}</p>
              </div>

              <!-- Creation Record -->
              <details v-if="selected.creation_record" class="group">
                <summary class="px-3 py-2 bg-gray-800/40 text-xs font-semibold text-indigo-400/80 uppercase tracking-wide cursor-pointer list-none flex items-center justify-between hover:bg-gray-800/70 transition-colors rounded-lg">
                  <span>🎨 {{ $t('detail.creationRecord') }}</span>
                  <span class="text-gray-500 font-normal normal-case">
                    {{ $t('detail.creationMethod_' + selected.creation_record.method) }}
                    <!-- Who it is of, on the summary line. The cast chips below
                         say it too, but this row is the one you read without
                         opening anything, and a shoot with no name on it is
                         how a photo of nobody sat on somebody's page. -->
                    <template v-if="selected.character_name">
                      &middot; {{ selected.character_name }}
                      <template v-if="selected.partner_character_name">
                        &amp; {{ selected.partner_character_name }}
                      </template>
                    </template>
                    &middot;
                    {{ new Date(selected.creation_record.recorded_at).toLocaleDateString() }}
                  </span>
                </summary>
                <div class="mt-2 space-y-2">
                  <!-- Source image thumbnails + weight badges -->
                  <div v-if="selected.creation_record.source_images?.length" class="flex flex-wrap gap-1.5">
                    <div v-for="src in selected.creation_record.source_images" :key="src.sha256"
                         class="relative cursor-pointer rounded overflow-hidden hover:ring-1 hover:ring-indigo-400 transition-all"
                         :title="src.sha256.slice(0,8) + ' (' + Math.round(src.weight * 100) + '%)'"
                         @click="navigateToSource(src.sha256)">
                      <img :src="`/api/thumbnails/${src.sha256}.webp`" class="w-14 h-14 object-cover" loading="lazy" />
                      <span class="absolute bottom-0 right-0 bg-black/70 text-white text-[9px] px-1 rounded-tl leading-4">
                        {{ Math.round(src.weight * 100) }}%
                      </span>
                    </div>
                  </div>
                  <!-- Creative intent -->
                  <p v-if="selected.creation_record.instruction"
                     class="text-xs text-gray-300 italic leading-relaxed">
                    "{{ selected.creation_record.instruction }}"
                  </p>
                  <p v-if="selected.creation_record.inspire_context?.mode"
                     class="text-xs text-indigo-300/70">
                    ✦ {{ $t('detail.creationInspireMode') }}: {{ selected.creation_record.inspire_context.mode }}
                  </p>
                  <!-- The check: did the picture actually show the sheet? -->
                  <div v-if="selected.sheet_check && !selected.sheet_check.error">
                    <template v-if="selected.sheet_check.missed?.length">
                      <p class="text-xs text-amber-300/90 font-medium">
                        ⚠ {{ $t('detail.sheetCheckMissed', { n: selected.sheet_check.missed.length }) }}
                      </p>
                      <ul class="mt-1 space-y-0.5">
                        <li v-for="(m, i) in selected.sheet_check.missed" :key="i"
                            class="flex gap-2 text-[11px] leading-snug">
                          <span class="text-amber-200/70 shrink-0 w-28 truncate"
                                :title="m.person ? m.box + ' — ' + m.who : m.box">
                            {{ m.person ? m.box + ' (' + m.who + ')' : m.box }}
                          </span>
                          <span class="text-gray-400 truncate" :title="m.value">{{ m.value }}</span>
                        </li>
                      </ul>
                      <button v-if="selected.creation_record.scene_sheet"
                              @click="rerollEmphasising(selected)" :disabled="refining"
                              :title="$t('detail.sheetCheckRerollTip')"
                              class="mt-1.5 px-2.5 py-1 rounded-lg border border-amber-700/60 bg-amber-950/40 text-amber-200 hover:bg-amber-900/50 transition disabled:opacity-40 text-[11px]">
                        {{ $t('detail.sheetCheckReroll') }}
                      </button>
                    </template>
                    <p v-else-if="selected.sheet_check.checked"
                       class="text-[11px] text-emerald-400/70">
                      ✓ {{ $t('detail.sheetCheckClean', { n: selected.sheet_check.checked }) }}
                    </p>
                  </div>
                  <!-- Technical settings -->
                  <dl class="grid grid-cols-2 gap-x-3 gap-y-0.5 text-[10px] text-gray-500">
                    <template v-if="selected.creation_record.workflow_name">
                      <dt>{{ $t('detail.creationWorkflow') }}</dt>
                      <dd class="text-gray-400">{{ selected.creation_record.workflow_name }}</dd>
                    </template>
                    <template v-if="selected.creation_record.prompt_style">
                      <dt>{{ $t('detail.creationStyle') }}</dt>
                      <dd class="text-gray-400">{{ selected.creation_record.prompt_style }}</dd>
                    </template>
                    <template v-if="selected.creation_record.temperature != null">
                      <dt>{{ $t('detail.creationTemperature') }}</dt>
                      <dd class="text-gray-400">{{ selected.creation_record.temperature }}</dd>
                    </template>
                  </dl>
                </div>
              </details>

              <div v-if="selected.params && Object.keys(selected.params).length">
                <p class="text-xs font-semibold text-gray-500 uppercase tracking-wide mb-1">{{ $t('detail.sectionParameters') }}</p>
                <dl class="grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs bg-gray-800 rounded-lg p-2.5">
                  <template v-for="(v, k) in selected.params" :key="k">
                    <dt class="text-gray-500 truncate">{{ k }}</dt>
                    <dd class="text-gray-300">{{ v }}</dd>
                  </template>
                </dl>
              </div>

              <div class="pt-2 border-t border-gray-800 text-xs text-gray-600 space-y-0.5">
                <p>{{ selected.size ? (selected.size/1024).toFixed(0)+' KB' : '' }}</p>
                <p class="font-mono break-all">{{ selected.sha256 }}</p>
                <button
                  @click="openRawMetadata(selected.sha256)"
                  class="mt-1 text-xs text-gray-500 hover:text-gray-300 underline underline-offset-2 transition-colors">
                  Raw Metadata
                </button>
              </div>

              </div><!-- /scrollable body -->
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Raw Metadata Modal ── -->
    <Teleport to="body">
      <div v-if="rawMetadataModal.open"
        class="fixed inset-0 z-[var(--z-modal)] bg-black/80 flex items-center justify-center p-4"
        @click.self="rawMetadataModal.open = false">
        <div class="bg-gray-900 rounded-xl w-full max-w-3xl max-h-[85vh] flex flex-col shadow-2xl border border-gray-700">
          <!-- header -->
          <div class="flex items-center justify-between px-5 py-3 border-b border-gray-700 shrink-0">
            <div>
              <p class="text-sm font-semibold text-gray-100">{{ $t('detail.sectionRawMetadata') }}</p>
              <p class="text-xs text-gray-500 font-mono">{{ rawMetadataModal.sha256?.slice(0, 16) }}…</p>
            </div>
            <button @click="rawMetadataModal.open = false" class="text-gray-500 hover:text-gray-200 text-xl leading-none">✕</button>
          </div>

          <!-- loading -->
          <div v-if="rawMetadataModal.loading" class="flex-1 flex items-center justify-center text-gray-500 text-sm">
            {{ $t('detail.rawMetaLoading') }}
          </div>

          <!-- error -->
          <div v-else-if="rawMetadataModal.error" class="flex-1 flex items-center justify-center text-red-400 text-sm px-5">
            {{ rawMetadataModal.error }}
          </div>

          <!-- content -->
          <div v-else class="flex-1 overflow-y-auto px-5 py-4 space-y-5">
            <div v-if="!rawMetadataModal.sections?.length" class="text-gray-500 text-sm">
              {{ $t('detail.rawMetaEmpty') }}
            </div>
            <div v-for="sec in rawMetadataModal.sections" :key="sec.key">
              <div class="flex items-center justify-between mb-1.5">
                <p class="text-xs font-semibold uppercase tracking-wide"
                  :class="sec.key === 'parameters' ? 'text-purple-400' : sec.key === 'prompt' ? 'text-blue-400' : 'text-gray-400'">
                  {{ sec.label }}
                </p>
                <button @click="copyToClipboard(sec.type === 'json' ? JSON.stringify(sec.content, null, 2) : sec.content)"
                  class="text-xs text-gray-600 hover:text-gray-300 transition-colors">{{ $t('detail.rawMetaCopy') }}</button>
              </div>
              <!-- plain text -->
              <pre v-if="sec.type === 'text'"
                class="text-xs text-gray-300 bg-gray-800 rounded-lg p-3 whitespace-pre-wrap break-words leading-relaxed max-h-60 overflow-y-auto font-mono">{{ sec.content }}</pre>
              <!-- JSON: show collapsed tree -->
              <div v-else class="bg-gray-800 rounded-lg overflow-hidden">
                <div class="flex gap-2 px-3 py-1.5 border-b border-gray-700">
                  <button @click="rawMetadataModal.expanded[sec.key] = !rawMetadataModal.expanded[sec.key]"
                    class="text-xs text-gray-400 hover:text-gray-200 transition-colors">
                    {{ rawMetadataModal.expanded[sec.key] ? $t('detail.rawMetaCollapse') : $t('detail.rawMetaExpand') }}
                  </button>
                  <button @click="copyToClipboard(JSON.stringify(sec.content, null, 2))"
                    class="text-xs text-gray-600 hover:text-gray-300 transition-colors ml-auto">{{ $t('detail.rawMetaJsonCopy') }}</button>
                </div>
                <pre v-if="rawMetadataModal.expanded[sec.key]"
                  class="text-xs text-gray-300 p-3 whitespace-pre overflow-auto max-h-96 font-mono leading-relaxed">{{ JSON.stringify(sec.content, null, 2) }}</pre>
                <p v-else class="text-xs text-gray-600 px-3 py-2">
                  {{ Array.isArray(sec.content) ? sec.content.length + ' items' : Object.keys(sec.content).length + ' keys' }}
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Similarity Graph Overlay ── -->
    <Teleport to="body">
      <div v-if="showSimilarityGraph"
        class="fixed inset-0 z-[var(--z-fullscreen-view)] bg-black/90 flex items-center justify-center"
        @click.self="closeSimilarityGraph">
        <div class="bg-gray-900 border border-gray-700 rounded-2xl shadow-2xl flex flex-col"
          style="width: 92vw; height: 92vh;">
          <div class="flex items-center gap-4 px-4 py-2.5 border-b border-gray-800 flex-shrink-0">
            <h3 class="text-sm font-semibold text-gray-200 shrink-0">{{ $t('detail.graphTitle') }}</h3>

            <!-- Depth selector -->
            <div class="flex items-center gap-1.5">
              <span class="text-xs text-gray-500 shrink-0">{{ $t('detail.graphDepth') }}</span>
              <div class="flex gap-1">
                <button v-for="d in [1, 2, 3, 4, 5]" :key="d"
                  @click="graphDepth = d"
                  :disabled="graphLoading"
                  :class="graphDepth === d
                    ? 'bg-violet-600 text-white'
                    : 'bg-gray-800 text-gray-400 hover:bg-gray-700 hover:text-gray-200'"
                  class="w-6 h-6 rounded text-xs font-bold transition-colors disabled:opacity-40">{{ d }}</button>
              </div>
            </div>

            <!-- Neighbors selector -->
            <div class="flex items-center gap-1.5">
              <span class="text-xs text-gray-500 shrink-0">{{ $t('detail.graphNeighbors') }}</span>
              <div class="flex gap-1">
                <button v-for="n in [4, 6, 8, 10]" :key="n"
                  @click="graphNeighbors = n"
                  :disabled="graphLoading"
                  :class="graphNeighbors === n
                    ? 'bg-violet-600 text-white'
                    : 'bg-gray-800 text-gray-400 hover:bg-gray-700 hover:text-gray-200'"
                  class="w-7 h-6 rounded text-xs font-bold transition-colors disabled:opacity-40">{{ n }}</button>
              </div>
            </div>

            <div class="flex items-center gap-3 ml-auto">
              <!-- Right-click hint -->
              <span class="text-xs text-gray-600 hidden sm:block">
                {{ $t('detail.graphRightClickHint') }}
              </span>

              <div v-if="graphLoading" class="flex items-center gap-1.5 text-xs text-violet-400">
                <svg class="w-3 h-3 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
                  <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
                </svg>
                {{ $t('detail.graphLoading') }}
              </div>
              <span v-else-if="graphData" class="text-xs text-gray-500">
                {{ graphData.nodes.length }} nodes · {{ graphData.edges.length }} edges
              </span>
              <button @click="closeSimilarityGraph"
                class="text-gray-500 hover:text-gray-300 w-7 h-7 flex items-center justify-center rounded hover:bg-gray-800 transition-colors text-lg leading-none shrink-0">✕</button>
            </div>
          </div>
          <div class="flex-1 relative overflow-hidden rounded-b-2xl">
            <canvas v-if="graphData"
              ref="graphCanvasRef"
              class="w-full h-full"
              @click="onGraphCanvasClick"
              @mousemove="onGraphCanvasHover" />
            <p v-else-if="!graphLoading" class="absolute inset-0 flex items-center justify-center text-sm text-gray-600">
              {{ $t('detail.graphEmpty') }}
            </p>
            <!-- Loading overlay — shown on top of existing canvas during reload -->
            <div v-if="graphLoading" class="absolute inset-0 flex items-center justify-center bg-gray-900/70 rounded-b-2xl">
              <svg class="w-10 h-10 animate-spin text-violet-400" fill="none" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"/>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"/>
              </svg>
            </div>

            <!-- Path clear button — visible only when a path is highlighted -->
            <Transition
              enter-active-class="transition-all duration-200"
              enter-from-class="opacity-0 scale-90"
              enter-to-class="opacity-100 scale-100"
              leave-active-class="transition-all duration-150"
              leave-from-class="opacity-100 scale-100"
              leave-to-class="opacity-0 scale-90">
              <button v-if="hasActivePath"
                @click="clearGraphPath"
                class="absolute bottom-3 right-3 flex items-center gap-1.5 px-3 py-1.5
                       bg-amber-500/20 hover:bg-amber-500/35 border border-amber-500/50
                       text-amber-300 text-xs font-semibold rounded-lg
                       backdrop-blur-sm transition-all shadow-lg select-none">
                <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.5">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12"/>
                </svg>
                {{ $t('detail.graphClearPath') }}
              </button>
            </Transition>

            <!-- Right-click context menu -->
            <Teleport to="body">
              <Transition
                enter-active-class="transition-all duration-150"
                enter-from-class="opacity-0 scale-95"
                enter-to-class="opacity-100 scale-100"
                leave-active-class="transition-all duration-100"
                leave-from-class="opacity-100 scale-100"
                leave-to-class="opacity-0 scale-95">
                <div v-if="graphContextMenu"
                  class="fixed z-[var(--z-toast)] py-1 rounded-xl shadow-2xl
                         bg-gray-900/95 backdrop-blur-md border border-gray-700/80"
                  :style="{
                    left: graphContextMenu.screenX + 'px',
                    top: graphContextMenu.screenY + 'px',
                    transformOrigin: 'top left'
                  }"
                  @click.stop>
                  <!-- Node name header -->
                  <div class="px-3 py-1.5 border-b border-gray-700/60">
                    <p class="text-[11px] font-semibold text-gray-400 truncate max-w-[200px]">
                      {{ graphContextMenu.node?.name || graphContextMenu.node?.sha256?.slice(0, 8) }}
                    </p>
                  </div>
                  <!-- Actions -->
                  <button @click="graphCtxHighlightPath"
                    class="w-full flex items-center gap-2.5 px-3 py-2 text-sm text-gray-200
                           hover:bg-amber-500/20 hover:text-amber-300 transition-colors text-left">
                    <svg class="w-4 h-4 text-amber-400 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                      <path stroke-linecap="round" stroke-linejoin="round"
                        d="M13.5 4.5L21 12m0 0l-7.5 7.5M21 12H3"/>
                    </svg>
                    {{ $t('detail.graphCtxPath') }}
                  </button>
                  <button @click="graphCtxNavigate"
                    class="w-full flex items-center gap-2.5 px-3 py-2 text-sm text-gray-200
                           hover:bg-violet-500/20 hover:text-violet-300 transition-colors text-left">
                    <svg class="w-4 h-4 text-violet-400 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                      <path stroke-linecap="round" stroke-linejoin="round"
                        d="M2.25 15.75l5.159-5.159a2.25 2.25 0 013.182 0l5.159 5.159m-1.5-1.5l1.409-1.409a2.25 2.25 0 013.182 0l2.909 2.909M18 12V3.75M18 3.75h-4.5M18 3.75l-4.5 4.5"/>
                    </svg>
                    {{ $t('detail.graphCtxOpen') }}
                  </button>
                </div>
              </Transition>
            </Teleport>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Bucket thumbnail popup ── -->
    <Teleport to="body">
      <Transition
        enter-active-class="transition duration-150 ease-out"
        enter-from-class="opacity-0 scale-95 translate-y-1"
        enter-to-class="opacity-100 scale-100 translate-y-0"
        leave-active-class="transition duration-100 ease-in"
        leave-from-class="opacity-100 scale-100 translate-y-0"
        leave-to-class="opacity-0 scale-95 translate-y-1">
        <div v-if="bucketHovered && selectedCount > 0"
          class="fixed z-[var(--z-popover)] bg-slate-900/95 backdrop-blur-md border border-purple-500/30 rounded-xl shadow-2xl p-2"
          :style="bucketPopupStyle"
          @mouseenter="bucketHovered = true"
          @mouseleave="bucketHovered = false">
          <div class="flex flex-wrap gap-1.5" style="max-width: 320px;">
            <img v-for="sha in [...selectedIds]" :key="sha"
              :src="`/api/thumbnails/${sha}.webp`"
              class="w-14 h-14 rounded-lg object-cover ring-1 ring-purple-500/40 flex-shrink-0" />
          </div>
        </div>
      </Transition>
    </Teleport>

    <!-- ── Per-bucket thumbnail hover preview ── -->
    <Teleport to="body">
      <Transition
        enter-active-class="transition duration-100 ease-out"
        enter-from-class="opacity-0 scale-90"
        enter-to-class="opacity-100 scale-100"
        leave-active-class="transition duration-75 ease-in"
        leave-from-class="opacity-100 scale-100"
        leave-to-class="opacity-0 scale-90">
        <div v-if="hoveredThumbnailSha"
          class="fixed z-[var(--z-popover)] pointer-events-none rounded-xl overflow-hidden ring-2 ring-purple-400/70 shadow-2xl"
          :style="hoveredThumbnailStyle">
          <img :src="`/api/thumbnails/${hoveredThumbnailSha}.webp`"
            class="w-28 h-28 object-cover block" />
        </div>
      </Transition>
    </Teleport>

    <!-- ── Session bucket tray ── -->
    <Teleport to="body">
      <div
        v-if="inspireHasSession || refineHasSession"
        class="fixed bottom-0 left-4 z-[var(--z-chrome)] pb-20 flex flex-col items-start gap-2 pointer-events-none">
        <!-- Inspiration session chip -->
        <div v-if="inspireHasSession"
          class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl shadow-xl backdrop-blur-sm
                 bg-indigo-950/90 border border-indigo-500/40 text-xs text-indigo-200
                 pointer-events-auto select-none transition-all
                 hover:bg-indigo-900/90 hover:border-indigo-400/60">
          <button @click="showInspire = true" class="flex items-center gap-1.5 flex-1">
            <span>🔮</span>
            <span class="font-medium">{{ $t('header.inspireChip') }}</span>
            <span v-if="inspireIsRunning"
              class="w-1.5 h-1.5 rounded-full bg-indigo-400 animate-pulse ml-0.5 inline-block"></span>
          </button>
          <button v-if="!inspireIsRunning"
            @click.stop="inspireReset()"
            class="w-4 h-4 rounded-full flex items-center justify-center ml-1
                   text-indigo-400 hover:text-white hover:bg-indigo-700 transition-colors text-[10px] leading-none">
            ✕
          </button>
        </div>
        <!-- Prompt refinement session chip -->
        <div v-if="refineHasSession"
          class="flex items-center gap-1.5 px-3 py-1.5 rounded-xl shadow-xl backdrop-blur-sm
                 bg-purple-950/90 border border-purple-500/40 text-xs text-purple-200
                 pointer-events-auto select-none transition-all
                 hover:bg-purple-900/90 hover:border-purple-400/60">
          <button @click="showRefine = true" class="flex items-center gap-1.5 flex-1">
            <span>⚗️</span>
            <span class="font-medium">{{ $t('header.refineChip') }}</span>
            <span v-if="refineIsRunning"
              class="w-1.5 h-1.5 rounded-full bg-purple-400 animate-pulse ml-0.5 inline-block"></span>
          </button>
          <button v-if="!refineIsRunning"
            @click.stop="clearRefineSession()"
            class="w-4 h-4 rounded-full flex items-center justify-center ml-1
                   text-purple-400 hover:text-white hover:bg-purple-700 transition-colors text-[10px] leading-none">
            ✕
          </button>
        </div>
      </div>
    </Teleport>

    <!-- ── Bottom Selection Tray ── -->
    <Teleport to="body">
      <div class="fixed bottom-0 left-0 right-0 z-[var(--z-chrome)] transition-transform duration-500 pointer-events-none"
        :style="`transform: translateY(${selectedCount > 0 ? '0' : '100%'}); transition-timing-function: cubic-bezier(0.4,0,0.2,1);`">
        <div class="mx-3 mb-3 pointer-events-auto">
          <div class="bg-slate-950/90 backdrop-blur-md border border-purple-500/25 rounded-2xl shadow-2xl shadow-black/60"
            style="box-shadow: 0 -4px 40px rgba(0,0,0,0.5), 0 0 0 1px rgba(168,85,247,0.15);">
            <div class="flex items-center gap-3 px-4 py-3">

              <!-- Status count -->
              <div ref="bucketBadgeRef" class="flex-shrink-0 flex items-center gap-2 cursor-default"
                @mouseenter="onBucketMouseEnter"
                @mouseleave="bucketHovered = false">
                <div class="w-5 h-5 rounded-full bg-purple-500 flex items-center justify-center">
                  <svg class="w-3 h-3 text-white" viewBox="0 0 12 12" fill="none">
                    <path d="M2 6l3 3 5-5" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
                  </svg>
                </div>
                <span class="text-sm font-semibold text-purple-300 whitespace-nowrap tabular-nums">{{ $t('tray.selected', { n: selectedCount }) }}</span>
              </div>

              <!-- Divider -->
              <div class="w-px h-8 bg-gray-700/60 flex-shrink-0"></div>

              <!-- Thumbnail scroll area -->
              <div class="flex-1 overflow-x-auto scrollbar-hide min-w-0">
                <div class="flex items-center gap-2 py-0.5">
                  <div v-for="sha in [...selectedIds]" :key="sha"
                    class="relative flex-shrink-0 group/thumb cursor-default"
                    @mouseenter="onThumbMouseEnter($event, sha)"
                    @mouseleave="hoveredThumbnailSha = null">
                    <img :src="`/api/thumbnails/${sha}.webp`"
                      class="w-10 h-10 rounded-lg object-cover ring-1 ring-purple-500/50 transition-all duration-200 group-hover/thumb:ring-2 group-hover/thumb:ring-purple-400 group-hover/thumb:brightness-90"
                      loading="lazy" />
                    <button
                      @click="removeFromSelection(sha)"
                      class="absolute -top-1.5 -right-1.5 w-4 h-4 bg-gray-700 hover:bg-red-600 rounded-full text-white flex items-center justify-center opacity-0 group-hover/thumb:opacity-100 transition-all duration-150 leading-none text-[10px] font-bold shadow-md">
                      ✕
                    </button>
                  </div>
                </div>
              </div>

              <!-- Divider -->
              <div class="w-px h-8 bg-gray-700/60 flex-shrink-0"></div>

              <!-- Action buttons -->
              <div class="flex items-center gap-2 flex-shrink-0">
                <button @click="openInspire"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-900/60 hover:bg-indigo-800/80 border border-indigo-500/40 hover:border-indigo-400/60 rounded-xl text-xs font-medium text-indigo-200 transition-all duration-150">
                  {{ $t('tray.inspire') }}
                </button>
                <button @click="openRefineFromTray"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-purple-800/60 hover:bg-purple-700/80 border border-purple-500/40 hover:border-purple-400/60 rounded-xl text-xs font-medium text-purple-200 transition-all duration-150">
                  {{ $t('tray.refine') }}
                </button>
                <button @click="openLoraFromTray"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-amber-900/50 hover:bg-amber-800/70 border border-amber-500/40 hover:border-amber-400/60 rounded-xl text-xs font-medium text-amber-200 transition-all duration-150">
                  {{ $t('tray.lora') }}
                </button>
                <button @click="openCompareFromTray" :disabled="selectedCount < 2" :title="$t('tray.compareHelp', { n: COMPARE_MAX })"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-sky-900/50 hover:bg-sky-800/70 border border-sky-500/40 hover:border-sky-400/60 rounded-xl text-xs font-medium text-sky-200 transition-all duration-150 disabled:opacity-40 disabled:cursor-not-allowed">
                  {{ $t('tray.compare') }}
                </button>
                <button @click="openLoraSheetFromTray" :title="$t('loraSheet.subtitle')"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-amber-900/50 hover:bg-amber-800/70 border border-amber-500/40 hover:border-amber-400/60 rounded-xl text-xs font-medium text-amber-200 transition-all duration-150">
                  {{ $t('tray.loraSheet') }}
                </button>
                <button @click="clearSelection"
                  class="flex items-center gap-1.5 px-3 py-1.5 bg-gray-800/60 hover:bg-gray-700/80 border border-gray-600/50 rounded-xl text-xs text-gray-400 hover:text-gray-200 transition-all duration-150">
                  {{ $t('tray.clear') }}
                </button>
              </div>

            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── LoRA buckets ── -->
    <LoraBucket
      v-if="loraMounted"
      :show="showLora"
      :incoming-shas="loraIncoming"
      @close="showLora = false; loraIncoming = []"
      @added="loraIncoming = []"
      @compare="openLoraSheetFromBucket"
      @toast="showToast($event.msg, $event.type)"
    />

    <!-- ── Compare board (gallery selection) ── -->
    <div v-if="showCompare"
      class="fixed inset-0 z-[var(--z-modal,9999)] flex items-center justify-center bg-black/60 backdrop-blur-sm p-2"
      @click.self="showCompare = false">
      <div role="dialog" aria-modal="true"
        class="relative w-full max-w-[min(98vw,2400px)] h-[94vh] flex flex-col rounded-2xl overflow-hidden bg-slate-950/95 border border-sky-500/30 shadow-2xl text-gray-200">
        <LoraCompareBoard :items="compareItems" source="gallery"
          @remove="removeFromCompare" @clear="showCompare = false" @close="showCompare = false"
          @toast="showToast($event.msg, $event.type)" />
      </div>
    </div>

    <!-- ── LoRA comparison sheet ── -->
    <LoraSheet
      v-if="loraSheetMounted"
      :show="showLoraSheet"
      :prefill="loraSheetPrefill"
      @close="showLoraSheet = false; loraSheetPrefill = null"
      @prefill-used="loraSheetPrefill = null"
      @toast="showToast($event.msg, $event.type)"
    />

    <!-- ── Analyzer Modal ── -->
    <AnalyzerModal
      v-if="analyzerMounted"
      v-model:show="showAnalyzer"
      :images="images"
      :jobs-map="jobsMap"
      @select-image="selected = $event"
      @search-tag="searchTag($event)"
      @toast="showToast($event.msg, $event.type)"
    />

    <!-- ── Inspire Panel ── -->
    <InspirePanel
      v-if="inspireMounted"
      v-model:show="showInspire"
      v-model:running="inspireRunning"
      :initial-slots="inspireInitialSlots"
      :selected-ids="inspireSelectedIds"
      @select-image="selected = $event"
      @toggle-image-selection="handleToggleImageSelection($event)"
      @send-to-refine="handleSendToRefine($event)"
      @send-to-refine-direct="handleSendToRefineDirect($event)"
      @toast="showToast($event.msg, $event.type)"
    />

    <!-- ── Invoke Panel ── -->
    <InvokePanel
      v-if="invokeMounted"
      :show="showInvoke"
      :comfyOffline="comfyOffline"
      @update:show="showInvoke = $event"
      @send-to-refine="handleInvokeSendToRefine($event)"
      @toast="showToast($event.msg, $event.type)"
      @select-image="openImageFromOracle($event)"
    />

    <!-- Muse roster — the "who with" screen, one layer under the studio.
         ここが素の --z-panel (600) なのは意図的 —— 撮影室は night-archive.css の
         .muse-root で --z-panel-muse (640) を強制するので、DOM の順に関わらず
         名簿の上に出る。ここを --z-panel-muse より上げないこと。 -->
    <CharacterGallery
      v-if="museGalleryMounted"
      :show="showMuseGallery"
      :workflows="workflows"
      :workflow="museGalleryWorkflow"
      :get-jobs-map="getJobsMap"
      :resume-available="museResume.available && !showMuse"
      :resume-name="museResume.name"
      @pick="pickMuseCharacter"
      @close="showMuseGallery = false"
      @toast="showToast($event.msg, $event.type)"
      @update:workflow="museGalleryWorkflow = $event"
      @start-duet-pair="startDuetPair"
      @resume="resumeMuseSession"
    />

    <ActressDiaryModal
      v-if="museDiaryMounted"
      :show="museDiaryModal.show"
      :character-id="museDiaryModal.characterId"
      :character-name="museDiaryModal.characterName"
      :open-diary-id="museDiaryModal.diaryId"
      @close="museDiaryModal.show = false"
      @toast="showToast($event.msg, $event.type)"
    />

    <CharacterDossier
      v-if="museDossierId"
      :character-id="museDossierId"
      :workflows="workflows"
      :workflow="museGalleryWorkflow"
      :get-jobs-map="getJobsMap"
      @close="museDossierId = ''"
      @pick="museDossierId = ''; pickMuseCharacter($event)"
      @toast="showToast($event.msg, $event.type)"
      @update:workflow="museGalleryWorkflow = $event"
    />

    <MusePanel
      v-if="museMounted"
      :show="showMuse"
      :comfyOffline="comfyOffline"
      :get-jobs-map="getJobsMap"
      :initial-character-id="musePendingCharacterId"
      :initial-partner-id="musePendingPartnerId"
      @update:show="onMuseShow"
      @session-state="onMuseSessionState"
      @select-image="openImageBySha($event)"
      @make-video="makeVideoFrom($event)"
      @toast="showToast($event.msg, $event.type)"
    />

    <VideoStudio
      v-if="videoStudioMounted"
      :show="showVideoStudio"
      :request="videoRequest"
      @update:show="showVideoStudio = $event"
      @toast="showToast($event.msg, $event.type)"
    />

        <!-- ── About modal ── -->
    <Teleport to="body">
      <div v-if="showAbout" class="fixed inset-0 z-[var(--z-panel)] bg-black/80 flex items-center justify-center p-4"
        @click.self="showAbout = false" @keydown.esc="showAbout = false">
        <div class="bg-gray-900 border border-gray-700 rounded-2xl shadow-2xl w-full max-w-sm flex flex-col items-center gap-5 p-8 relative">
          <button @click="showAbout = false"
            class="absolute top-3 right-3 text-gray-600 hover:text-gray-200 text-xl w-8 h-8 flex items-center justify-center rounded-lg hover:bg-gray-800 transition-colors">✕</button>

          <img src="/logo.png" alt="Ranbell Image" class="w-28 h-28 rounded-2xl shadow-lg" />

          <div class="text-center">
            <h2 class="text-xl font-bold text-purple-300 tracking-tight">Ranbell Image</h2>
            <p class="text-xs text-gray-500 mt-0.5">v{{ appVersion }}</p>
          </div>

          <p class="text-sm text-gray-400 text-center leading-relaxed whitespace-pre-line">{{ $t('about.tagline') }}</p>

          <div class="w-full border-t border-gray-800 pt-4 flex flex-col gap-1.5">
            <p class="text-xs text-gray-500 font-medium mb-0.5">{{ $t('about.stack') }}</p>
            <div class="flex justify-between text-xs">
              <span class="text-gray-500">Vector DB</span>
              <span class="text-gray-300">Qdrant</span>
            </div>
            <div class="flex justify-between text-xs">
              <span class="text-gray-500">Embedding</span>
              <span class="text-gray-300">Ollama</span>
            </div>
            <div class="flex justify-between text-xs">
              <span class="text-gray-500">Tagging</span>
              <span class="text-gray-300">WD14 Tagger</span>
            </div>
            <div class="flex justify-between text-xs">
              <span class="text-gray-500">Image Gen</span>
              <span class="text-gray-300">ComfyUI</span>
            </div>
            <div class="flex justify-between text-xs">
              <span class="text-gray-500">Frontend</span>
              <span class="text-gray-300">Vue 3 + Tailwind</span>
            </div>
          </div>
        </div>
      </div>
    </Teleport>


    <!-- ── Control Room ── -->
    <Teleport to="body">
      <Transition name="cr-slide">
        <ControlRoom
          v-if="controlRoomVisible"
          :jobsMap="jobsMap"
          :controlRoom="cr"
          :sseConnected="jobStreamConnected"
          :disks="disksRef"
          :diskCautionPct="diskCautionPct"
          :diskFaultPct="diskFaultPct"
          @close="controlRoomVisible = false"
          @retry="retryJob"
          @cancel="cancelJob"
          @retry-all-failed="retryAllFailed"
          @cancel-all-queued="cancelAllQueued"
          @reopen-refine="openRefineFromHistory"
        />
      </Transition>
    </Teleport>

    <!-- ── Toast ── -->

    <Teleport to="body">
      <Transition enter-from-class="opacity-0 translate-y-2" leave-to-class="opacity-0 translate-y-2">
        <div v-if="toast" class="fixed bottom-6 left-1/2 -translate-x-1/2 z-[var(--z-toast)] pointer-events-none">
          <div class="flex items-center gap-2.5 px-4 py-2.5 rounded-xl shadow-2xl text-sm font-medium transition-all duration-300"
            :class="{
              'bg-gray-800 border border-gray-700 text-gray-200': toast.type === 'info',
              'bg-green-900/90 border border-green-700/60 text-green-200': toast.type === 'success',
              'bg-red-900/90 border border-red-700/60 text-red-200': toast.type === 'error',
            }">
            <span v-if="toast.type === 'info'" class="text-base">ℹ️</span>
            <span v-else-if="toast.type === 'success'" class="text-base">✓</span>
            <span v-else class="text-base">✗</span>
            {{ toast.msg }}
          </div>
        </div>
      </Transition>
    </Teleport>


  <!-- ── API Token Prompt ── -->
  <Teleport to="body">
    <div v-if="showTokenPrompt"
      class="fixed inset-0 z-[var(--z-modal)] bg-black/80 flex items-center justify-center p-4">
      <div class="bg-gray-900 rounded-xl w-full max-w-sm shadow-2xl border border-gray-700 p-6 space-y-4">
        <h2 class="text-base font-semibold text-gray-100">{{ $t('header.tokenTitle') }}</h2>
        <p class="text-xs text-gray-400">
          {{ $t('header.tokenBody') }}<br>
          <!-- The variable's name is a parameter rather than markup: one sentence,
               one key. `<i18n-t>` would keep the <code> styling, but nothing else
               in this app uses that component and a cosmetic gain is not worth a
               mechanism nobody else reads. -->
          <span class="text-purple-300">{{ $t('header.tokenHint', { env: 'API_TOKEN' }) }}</span>
        </p>
        <input
          v-model="tokenInput"
          type="password"
          placeholder="RANBELL_IMAGE_API_TOKEN"
          class="w-full bg-gray-800 border border-gray-600 rounded-lg px-3 py-2 text-sm font-mono text-gray-200 focus:outline-none focus:border-purple-500"
          @keydown.enter="saveToken"
          autofocus
        />
        <div class="flex gap-2 justify-end">
          <button
            @click="saveToken"
            class="px-4 py-2 bg-purple-600 hover:bg-purple-500 rounded-lg text-sm font-medium transition-colors">
            {{ $t('header.tokenSave') }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>

  </div>
</template>

<style>
.scrollbar-hide::-webkit-scrollbar { display: none; }
.scrollbar-hide { -ms-overflow-style: none; scrollbar-width: none; }

/* ── Gallery cards ───────────────────────────────────────────────────────── */
/* Off-screen cards skip rendering and let the browser drop their decoded
   thumbnail bitmaps; the intrinsic size matches the h-48 thumb + caption so
   the scrollbar stays stable. */
.gallery-card {
  content-visibility: auto;
  contain-intrinsic-size: auto 254px;
}

/* ── Control Room Status Bar ─────────────────────────────────────────────── */
.cr-statusline {
  height: 3px;
  width: 100%;
  flex-shrink: 0;
  cursor: pointer;
  transition: height 0.15s ease, opacity 0.3s ease;
  opacity: 0.7;
}
.cr-statusline:hover { height: 5px; opacity: 1; }
.cr-statusline--nominal { background: #3d6b50; }
.cr-statusline--caution { background: #b8860b; box-shadow: 0 0 6px rgba(184,134,11,0.6); }
.cr-statusline--fault   { background: #cc3333; box-shadow: 0 0 8px rgba(204,51,51,0.8); }

/* ── Control Room Slide Transition ───────────────────────────────────────── */
.cr-slide-enter-active { transition: transform 200ms ease-out; }
.cr-slide-leave-active { transition: transform 150ms ease-in; }
.cr-slide-enter-from,
.cr-slide-leave-to { transform: translateY(-100%); }

/* ── Fade Transition ─────────────────────────────────────────────────────── */
.fade-enter-active { transition: opacity 200ms ease; }
.fade-leave-active { transition: opacity 150ms ease; }
.fade-enter-from,
.fade-leave-to { opacity: 0; }
</style>
