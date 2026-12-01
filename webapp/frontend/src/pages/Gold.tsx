/**
 * Gold Set: read, check and edit the Ask the Graph gold set (evaluation/ask_gold_set.csv).
 *
 * For the author's review of every gold question before the evaluation runs (Q1). Each
 * question's reference query can be run through the same read-only check as
 * `python -m evaluation.check_gold_set`, and its rows read in full. Edits are kept per
 * question until saved, so moving between questions loses nothing. Saving writes that one
 * row back to the CSV (column order and quoting kept, so `git diff` shows the change).
 * Once evaluation runs have used the file, the page is read-only (gold_api.py).
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, ChevronDown, ChevronUp, ListChecks, Loader2, Lock, Play, Plus, RotateCcw, Save, Search, Trash2, XCircle } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { RowsTable } from '@/components/ask/RowsView'
import { CypherBlock } from '@/components/ask/parts'
import { PageContainer } from '@/components/layout/AppShell'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { ApiError, getJson } from '@/lib/api'
import type { RunStep } from '@/lib/ask'
import { cn } from '@/lib/utils'

interface GoldQuestion {
  id: string
  template: string
  question: string
  reference_cypher: string
  compare: string
  origin: string
  status: string
}
type Editable = Pick<GoldQuestion, 'template' | 'question' | 'reference_cypher' | 'compare' | 'status'>
const EDITABLE: (keyof Editable)[] = ['template', 'question', 'reference_cypher', 'compare', 'status']

interface GoldData {
  questions: GoldQuestion[]
  templates: string[]
  compares: string[]
  file: string
  sha256: string
  evaluation_runs: number
}

interface CheckResult {
  ok: boolean
  message: string
  result: RunStep | null
  /** What was checked, so a later edit marks the result as out of date. */
  cypher: string
  compare: string
}

const COMPARE_HINT: Record<string, string> = {
  set: 'Rows must match as a set (order ignored)',
  'ordered top-k': 'Rows must match in order',
  refusal: 'Unanswerable: the model should refuse. The optional proof query must return n = 0',
}

const today = () => new Date().toISOString().slice(0, 10)

/** The unsaved new question. It gets the next free id (q36, …) from the backend on save. */
const NEW = '__new__'
const BLANK: GoldQuestion = {
  id: NEW, template: 'lookup', question: '', reference_cypher: '', compare: 'set', origin: '(new)', status: `drafted ${today()}`,
}
const reviewed = (q: { status: string }) => /reviewed by the author \d{4}-\d{2}-\d{2}/.test(q.status) && !/not yet reviewed/.test(q.status)

async function send<T>(method: 'POST' | 'PUT' | 'DELETE', path: string, body: unknown): Promise<T> {
  const res = await fetch(`/api${path}`, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const b = await res.json()
      detail = typeof b.detail === 'string' ? b.detail : JSON.stringify(b.detail ?? b)
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

const checkQuery = (q: Editable) => send<Omit<CheckResult, 'cypher' | 'compare'>>('POST', '/gold/check', { reference_cypher: q.reference_cypher, compare: q.compare })

const fieldClass =
  'w-full rounded-lg border border-input bg-transparent px-2.5 py-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:opacity-60 dark:bg-input/30'

function Label({ children, hint }: { children: React.ReactNode; hint?: string }) {
  return (
    <div className="mb-1 flex items-baseline gap-2 text-xs font-medium text-muted-foreground">
      {children}
      {hint && <span className="font-normal">{hint}</span>}
    </div>
  )
}

function CheckBadge({ check, stale }: { check?: CheckResult; stale?: boolean }) {
  if (!check) return <span className="size-2 rounded-full bg-muted-foreground/30" title="Not checked in this session" />
  return (
    <span
      className={cn('size-2 rounded-full', stale ? 'bg-amber-400' : check.ok ? 'bg-emerald-500' : 'bg-red-500')}
      title={stale ? 'Edited since the last check' : check.message}
    />
  )
}

export default function Gold() {
  const qc = useQueryClient()
  const { data, isPending, isError, error } = useQuery({
    queryKey: ['gold'],
    queryFn: ({ signal }) => getJson<GoldData>('/gold', {}, signal),
    staleTime: Infinity,
  })
  const [picked, setPicked] = useState<string | null>(null)
  const [drafts, setDrafts] = useState<Record<string, Editable>>({})
  const [checks, setChecks] = useState<Record<string, CheckResult>>({})
  const [busy, setBusy] = useState<string | null>(null) // id being checked, or 'all'
  const [saving, setSaving] = useState(false)
  const [template, setTemplate] = useState<string>('all')
  const [search, setSearch] = useState('')
  const [showReviewed, setShowReviewed] = useState(true)
  const [editCypher, setEditCypher] = useState(false)

  const questions = useMemo(() => data?.questions ?? [], [data])
  const locked = (data?.evaluation_runs ?? 0) > 0
  const visible = questions.filter(
    (q) =>
      (template === 'all' || q.template === template) &&
      (showReviewed || !reviewed(drafts[q.id] ?? q)) &&
      (!search || `${q.id} ${q.question} ${q.reference_cypher}`.toLowerCase().includes(search.toLowerCase())),
  )

  const selected = picked ?? questions[0]?.id ?? null
  const setSelected = (id: string) => {
    setPicked(id)
    setEditCypher(false)
  }

  const isNew = selected === NEW
  const saved = isNew ? BLANK : questions.find((q) => q.id === selected)
  const current: Editable | undefined = saved && (drafts[saved.id] ?? saved)
  const dirty = (id: string) => {
    const q = id === NEW ? BLANK : questions.find((x) => x.id === id)
    const d = drafts[id]
    return !!q && !!d && EDITABLE.some((k) => d[k] !== q[k])
  }
  const check = saved ? checks[saved.id] : undefined
  const stale = (id: string) => {
    const c = checks[id]
    const q = drafts[id] ?? (id === NEW ? BLANK : questions.find((x) => x.id === id))
    return !!c && !!q && (c.cypher !== q.reference_cypher || c.compare !== q.compare)
  }

  const edit = (patch: Partial<Editable>) => {
    if (!saved || !current) return
    setDrafts((d) => ({ ...d, [saved.id]: { ...current, ...patch } }))
  }

  const runCheck = async (id: string, q: Editable) => {
    const out = await checkQuery(q)
    setChecks((c) => ({ ...c, [id]: { ...out, cypher: q.reference_cypher, compare: q.compare } }))
    return out
  }

  const onCheck = async () => {
    if (!saved || !current) return
    setBusy(saved.id)
    try {
      await runCheck(saved.id, current)
    } catch (err) {
      toast.error('Check failed', { description: String((err as Error).message) })
    } finally {
      setBusy(null)
    }
  }

  const onCheckAll = async () => {
    setBusy('all')
    let failed = 0
    try {
      for (const q of questions) {
        const out = await runCheck(q.id, drafts[q.id] ?? q)
        failed += out.ok ? 0 : 1
      }
      if (failed) toast.warning(`${failed} question(s) need attention`)
      else toast.success(`All ${questions.length} questions pass the check`)
    } catch (err) {
      toast.error('Check all stopped', { description: String((err as Error).message) })
    } finally {
      setBusy(null)
    }
  }

  const forget = (id: string) => {
    const drop = <T,>(m: Record<string, T>) => {
      const { [id]: _, ...rest } = m
      return rest
    }
    setDrafts(drop)
    setChecks(drop)
  }

  const onNew = () => {
    setPicked(NEW)
    setEditCypher(true)
  }

  const onSave = async () => {
    if (!saved || !current || !data) return
    setSaving(true)
    if (isNew) {
      try {
        const out = await send<{ question: GoldQuestion; sha256: string }>('POST', '/gold', { ...current, sha256: data.sha256 })
        qc.setQueryData<GoldData>(['gold'], (d) => d && { ...d, sha256: out.sha256, questions: [...d.questions, out.question] })
        const check = checks[NEW]
        forget(NEW)
        if (check) setChecks((c) => ({ ...c, [out.question.id]: check }))
        setSelected(out.question.id)
        toast.success(`${out.question.id} added to ${data.file}`)
      } catch (err) {
        toast.error('New question not added', { description: String((err as Error).message) })
      } finally {
        setSaving(false)
      }
      return
    }
    try {
      const out = await send<{ question: GoldQuestion; sha256: string }>('PUT', `/gold/${encodeURIComponent(saved.id)}`, { ...current, sha256: data.sha256 })
      qc.setQueryData<GoldData>(['gold'], (d) =>
        d && { ...d, sha256: out.sha256, questions: d.questions.map((q) => (q.id === saved.id ? out.question : q)) },
      )
      setDrafts((d) => {
        const { [saved.id]: _, ...rest } = d
        return rest
      })
      toast.success(`${saved.id} saved to ${data.file}`)
    } catch (err) {
      toast.error(`${saved.id} not saved`, { description: String((err as Error).message) })
    } finally {
      setSaving(false)
    }
  }

  const onRevert = () => {
    if (!saved) return
    setDrafts((d) => {
      const { [saved.id]: _, ...rest } = d
      return rest
    })
  }

  const onDelete = async () => {
    if (!saved || !data || isNew) return
    if (!window.confirm(`Remove ${saved.id} from the gold set?\n\n"${saved.question}"\n\nThe other ids stay as they are. Git keeps the old row until you commit.`)) return
    const i = visible.findIndex((q) => q.id === saved.id)
    const next = visible[i + 1] ?? visible[i - 1]
    try {
      const out = await send<{ removed: string; sha256: string }>('DELETE', `/gold/${encodeURIComponent(saved.id)}`, { sha256: data.sha256 })
      qc.setQueryData<GoldData>(['gold'], (d) => d && { ...d, sha256: out.sha256, questions: d.questions.filter((q) => q.id !== out.removed) })
      forget(saved.id)
      if (next) setSelected(next.id)
      else setPicked(null)
      toast.success(`${out.removed} removed from ${data.file}`)
    } catch (err) {
      toast.error(`${saved.id} not removed`, { description: String((err as Error).message) })
    }
  }

  const markReviewed = () => {
    if (!check?.ok) return
    edit({ status: `checked against graph ${today()}; reviewed by the author ${today()}` })
  }

  const move = (step: number) => {
    const i = visible.findIndex((q) => q.id === selected)
    const next = visible[Math.min(visible.length - 1, Math.max(0, (i < 0 ? 0 : i) + step))]
    if (next) setSelected(next.id)
  }

  const unsaved = questions.filter((q) => dirty(q.id)).length + (dirty(NEW) ? 1 : 0)
  const reviewedCount = questions.filter((q) => reviewed(q)).length
  const checkedOk = questions.filter((q) => checks[q.id]?.ok && !stale(q.id)).length
  const checkedBad = questions.filter((q) => checks[q.id] && !checks[q.id].ok && !stale(q.id)).length

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (unsaved) e.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [unsaved])

  return (
    <PageContainer className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1">
          <h1 className="flex items-center gap-2 text-xl font-semibold">
            <ListChecks className="size-5" /> Gold Set
          </h1>
          <p className="text-sm text-muted-foreground">
            The Ask the Graph gold questions{data && <> in <code className="text-xs">{data.file}</code></>}. Run each reference query, read its rows, and edit
            the question if needed. Saving writes to the CSV; commit it before the evaluation runs.
          </p>
        </div>
        {data && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>{questions.length} questions</span>
            <span>{reviewedCount} reviewed</span>
            <span className="text-emerald-700 dark:text-emerald-400">{checkedOk} pass</span>
            {checkedBad > 0 && <span className="text-red-700 dark:text-red-400">{checkedBad} fail</span>}
            {unsaved > 0 && <span className="font-medium text-amber-700 dark:text-amber-400">{unsaved} unsaved</span>}
            {!locked && (
              <Button size="sm" variant="outline" onClick={onNew}>
                <Plus className="size-3.5" /> New question
              </Button>
            )}
            <Button size="sm" variant="outline" disabled={!!busy} onClick={onCheckAll}>
              {busy === 'all' ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />} Check all
            </Button>
          </div>
        )}
      </div>

      {locked && (
        <div className="flex items-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-900 dark:text-amber-200">
          <Lock className="size-4" />
          {data!.evaluation_runs} evaluation run(s) already used this gold set, so it is read-only here. Those runs stored the file's hash.
        </div>
      )}

      {isPending && <Skeleton className="h-[60vh] w-full" />}
      {isError && <div className="text-sm text-red-600">Could not load the gold set: {String((error as Error).message)}</div>}

      {data && (
        <div className="grid gap-4 lg:grid-cols-[minmax(260px,340px)_1fr]">
          {/* ------------------------------------------------------------------ list */}
          <div className="flex min-h-0 flex-col gap-2">
            <div className="relative">
              <Search className="absolute top-2.5 left-2.5 size-3.5 text-muted-foreground" />
              <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search id, question or Cypher" className="pl-8" />
            </div>
            <div className="flex items-center gap-2">
              <select value={template} onChange={(e) => setTemplate(e.target.value)} className={cn(fieldClass, 'py-1.5 text-xs')} aria-label="Template filter">
                <option value="all">All templates</option>
                {data.templates.map((t) => (
                  <option key={t} value={t}>
                    {t} ({questions.filter((q) => q.template === t).length})
                  </option>
                ))}
              </select>
              <label className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
                <input type="checkbox" checked={showReviewed} onChange={(e) => setShowReviewed(e.target.checked)} /> reviewed
              </label>
            </div>
            <div className="max-h-[70vh] overflow-y-auto rounded-lg border">
              {visible.length === 0 && <div className="p-4 text-center text-sm text-muted-foreground">No questions match.</div>}
              {visible.map((q) => {
                const d = drafts[q.id] ?? q
                return (
                  <button
                    key={q.id}
                    onClick={() => setSelected(q.id)}
                    className={cn(
                      'flex w-full items-start gap-2 border-b px-3 py-2 text-left last:border-b-0 hover:bg-muted/50',
                      q.id === selected && 'bg-muted',
                    )}
                  >
                    <span className="mt-1.5 flex shrink-0 items-center">
                      {busy === q.id ? <Loader2 className="size-2.5 animate-spin" /> : <CheckBadge check={checks[q.id]} stale={stale(q.id)} />}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <span className="font-mono font-medium text-foreground">{q.id}</span>
                        <span>{d.template}</span>
                        {reviewed(d) && <CheckCircle2 className="size-3 text-emerald-600" aria-label="Reviewed" />}
                        {dirty(q.id) && <span className="ml-auto text-amber-600" title="Unsaved changes">●</span>}
                      </span>
                      <span className="line-clamp-2 text-sm">{d.question}</span>
                    </span>
                  </button>
                )
              })}
            </div>
          </div>

          {/* ---------------------------------------------------------------- editor */}
          {saved && current && (
            <div className="min-w-0 space-y-4 rounded-lg border p-4">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-lg font-semibold">{isNew ? 'New question' : saved.id}</span>
                <span className="text-xs text-muted-foreground">
                  {isNew ? 'gets the next free id when you save' : `origin: ${saved.origin}`}
                </span>
                <div className="ml-auto flex items-center gap-1">
                  <Button size="icon" variant="ghost" className="size-8" onClick={() => move(-1)} aria-label="Previous question">
                    <ChevronUp className="size-4" />
                  </Button>
                  <Button size="icon" variant="ghost" className="size-8" onClick={() => move(1)} aria-label="Next question">
                    <ChevronDown className="size-4" />
                  </Button>
                </div>
              </div>

              <div>
                <Label>Question</Label>
                <textarea
                  value={current.question}
                  disabled={locked}
                  onChange={(e) => edit({ question: e.target.value })}
                  rows={2}
                  className={cn(fieldClass, 'resize-y text-base')}
                />
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <Label>Template</Label>
                  <select value={current.template} disabled={locked} onChange={(e) => edit({ template: e.target.value })} className={fieldClass}>
                    {data.templates.map((t) => <option key={t} value={t}>{t}</option>)}
                  </select>
                </div>
                <div>
                  <Label hint={COMPARE_HINT[current.compare]}>Compare</Label>
                  <select value={current.compare} disabled={locked} onChange={(e) => edit({ compare: e.target.value })} className={fieldClass}>
                    {data.compares.map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>
                </div>
              </div>

              <div>
                <div className="flex items-center">
                  <Label hint={current.compare === 'refusal' ? 'optional proof query; must return n = 0' : undefined}>Reference Cypher</Label>
                  {!locked && (
                    <Button size="sm" variant="ghost" className="ml-auto h-6 text-xs" onClick={() => setEditCypher((v) => !v)}>
                      {editCypher ? 'Done' : 'Edit'}
                    </Button>
                  )}
                </div>
                {editCypher ? (
                  <textarea
                    value={current.reference_cypher}
                    onChange={(e) => edit({ reference_cypher: e.target.value })}
                    rows={Math.min(16, Math.max(4, Math.ceil(current.reference_cypher.length / 90)))}
                    spellCheck={false}
                    className={cn(fieldClass, 'resize-y font-mono text-[12px] leading-relaxed')}
                  />
                ) : current.reference_cypher ? (
                  <CypherBlock cypher={current.reference_cypher} className="[&_pre]:whitespace-pre-wrap" />
                ) : (
                  <div className="rounded-md border border-dashed px-3 py-3 text-sm text-muted-foreground">No reference query.</div>
                )}
              </div>

              <div>
                <Label>Status</Label>
                <div className="flex flex-wrap gap-2">
                  <Input value={current.status} disabled={locked} onChange={(e) => edit({ status: e.target.value })} className="min-w-[240px] flex-1" />
                  {!locked && (
                    <Button
                      variant="outline"
                      disabled={!check?.ok || stale(saved.id)}
                      onClick={markReviewed}
                      title={check?.ok && !stale(saved.id) ? 'Set the status to checked and reviewed today' : 'Run the check (and pass it) first'}
                    >
                      <CheckCircle2 className="size-4" /> Mark reviewed
                    </Button>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t pt-4">
                <Button onClick={onCheck} disabled={!!busy || (!current.reference_cypher.trim() && current.compare !== 'refusal')}>
                  {busy === saved.id ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />} Run check
                </Button>
                {!locked && (
                  <>
                    <Button variant="outline" onClick={onSave} disabled={!dirty(saved.id) || saving}>
                      {saving ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />} {isNew ? 'Add to gold set' : 'Save'}
                    </Button>
                    <Button variant="ghost" onClick={onRevert} disabled={!dirty(saved.id)}>
                      <RotateCcw className="size-4" /> {isNew ? 'Clear' : 'Revert'}
                    </Button>
                    {!isNew && (
                      <Button variant="ghost" className="ml-auto text-red-600 hover:text-red-700" onClick={onDelete}>
                        <Trash2 className="size-4" /> Remove
                      </Button>
                    )}
                  </>
                )}
                {dirty(saved.id) && <span className="text-xs text-amber-700 dark:text-amber-400">Unsaved changes</span>}
              </div>

              {check && (
                <div className="space-y-2">
                  <div
                    className={cn(
                      'flex items-center gap-2 rounded-md border px-3 py-2 text-sm',
                      stale(saved.id)
                        ? 'border-amber-500/40 bg-amber-500/10'
                        : check.ok
                          ? 'border-emerald-500/40 bg-emerald-500/10'
                          : 'border-red-500/40 bg-red-500/10',
                    )}
                  >
                    {check.ok ? <CheckCircle2 className="size-4 text-emerald-600" /> : <XCircle className="size-4 text-red-600" />}
                    <span className="font-mono text-xs">{check.message}</span>
                    {stale(saved.id) && <span className="ml-auto text-xs">edited since this check; run it again</span>}
                  </div>
                  {check.result?.error && <pre className="overflow-x-auto rounded-md bg-muted p-2 text-xs whitespace-pre-wrap">{check.result.error}</pre>}
                  {check.result && check.result.ok && <RowsTable result={check.result} fileName={`gold-${saved.id}`} />}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </PageContainer>
  )
}
