// Saving a LoRA comparison sheet (or its pinned pictures) as one PNG: which
// captions to write on it, remembered in the browser, and the download.

export const CAPTIONS = ['strength', 'lora', 'model', 'details']
const LS_CAPTIONS = 'ranbell.loraSheet.captions'

export function readCaptions() {
  try {
    const v = JSON.parse(localStorage.getItem(LS_CAPTIONS) || 'null')
    if (Array.isArray(v)) return CAPTIONS.filter(c => v.includes(c))
  } catch {}
  return [...CAPTIONS]
}

export function saveCaptions(v) {
  try { localStorage.setItem(LS_CAPTIONS, JSON.stringify(v)) } catch {}
}

// The pins that belong to the given sheets, in pin order, as the API takes them.
export function pinItems(pins, sheetIds) {
  const ids = new Set(sheetIds)
  return pins.filter(p => ids.has(p.sheet_id) && p.key).map(p => ({ sheet_id: p.sheet_id, key: p.key }))
}

// GET (body null) or POST JSON, then save the answer under `name`.
export async function downloadPng(url, body, name) {
  const resp = await fetch(url, body == null ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  if (!resp.ok) throw new Error(`${resp.status}`)
  const href = URL.createObjectURL(await resp.blob())
  const a = document.createElement('a')
  a.href = href
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(href), 10000)
}
