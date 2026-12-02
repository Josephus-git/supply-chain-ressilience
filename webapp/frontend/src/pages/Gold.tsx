/**
 * Gold Set: read, check and edit the gold set (evaluation/assess_sample.csv).
 *
 * The gold set is the Risk Assessment sample (EVALUATION_PLAN §2.17): queries with items
 * and the buyer's question (parts mode; R28) and typed questions (describe mode). A typed question has a reference
 * query and the suppliers it should find; the query can be run through the same check as
 * `python -m evaluation.check_gold_set`, its rows read in full, and its suppliers taken as
 * the expected set. Queries with items are the agreed sample: only their question, review
 * status and notes are edited here. Edits are kept per query until saved, so moving between queries
 * loses nothing. Saving writes that query back to the CSV (column order and quoting kept, so
 * `git diff` shows the change). Once evaluation runs have used the file, the page is
 * read-only (gold_api.py).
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

interface GoldItem {
  n: string
  item_text: string
  source: string
  product_id: string
  in_scope: string
  notes: string
}

type Kind = 'items_question' | 'typed'
const KIND_LABEL: Record<Kind, string> = { items_question: 'Items + question', typed: 'Typed' }

interface GoldQuery {
  id: string
  set: 'main' | 'out_of_scope'
  mode: 'parts' | 'describe'
  kind: Kind
  goal: string
  as_of_date: string
  date_mode: 'chosen' | 'random'
  date_reason: string
  question: string
  reference_cypher: string
  compare: string
  expected_supplier_ids: string[]
  origin: string
  status: string
  notes: string
  items: GoldItem[]
}
type Editable = Pick<
  GoldQuery,
  'question' | 'goal' | 'reference_cypher' | 'compare' | 'expected_supplier_ids' | 'as_of_date' | 'date_mode' | 'date_reason' | 'status' | 'notes'
>
const EDITABLE: (keyof Editable)[] = ['question', 'goal', 'reference_cypher', 'compare', 'expected_supplier_ids', 'as_of_date', 'date_mode', 'date_reason', 'status', 'notes']
const pick = (q: GoldQuery & { set?: string }): Editable & { set?: string } => ({
  ...Object.fromEntries(EDITABLE.map((k) => [k, q[k]])),
  set: q.set,
}) as Editable & { set?: string }

interface GoldData {
  queries: GoldQuery[]
  compares: string[]
  file: string
  sha256: string
  evaluation_runs: number
}

interface CheckResult {
  ok: boolean
  message: string
  result: RunStep | null
  supplier_ids: string[]
  /** What was checked, so a later edit marks the result as out of date. */
  cypher: string
  compare: string
  expected: string
}

const COMPARE_HINT: Record<string, string> = {
  set: 'The candidates should be exactly the expected suppliers',
  refusal: 'Out of scope: the system should refuse. The optional proof query must return n = 0',
}

const today = () => new Date().toISOString().slice(0, 10)
const same = (a: string[], b: string[]) => a.length === b.length && [...a].sort().every((x, i) => x === [...b].sort()[i])
const differs = (a: Editable, b: Editable) => EDITABLE.some((k) => (k === 'expected_supplier_ids' ? !same(a[k], b[k]) : a[k] !== b[k]))
const itemsText = (q: GoldQuery) => q.items.map((i) => i.item_text).join(' · ')
const label = (q: GoldQuery, d?: Partial<Editable>) =>
  q.kind === 'typed' ? (d?.question ?? q.question) : `${d?.goal ?? q.goal} — ${itemsText(q)}`

/** The unsaved new typed question. It gets the next free id (d21, o14, …) on save. */
const NEW = '__new__'
const blank = (): GoldQuery => ({
  id: NEW, set: 'main', mode: 'describe', kind: 'typed', goal: '', as_of_date: today(), date_mode: 'chosen', date_reason: '', question: '',
  reference_cypher: '', compare: 'set', expected_supplier_ids: [], origin: '(new)', status: `drafted ${today()}`, notes: '', items: [],
})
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

const checkQuery = (q: Editable) =>
  send<Omit<CheckResult, 'cypher' | 'compare' | 'expected'>>('POST', '/gold/check', {
    reference_cypher: q.reference_cypher,
    compare: q.compare,
    expected_supplier_ids: q.compare === 'set' ? q.expected_supplier_ids : null,
  })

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

function Tag({ children, tone = 'muted' }: { children: React.ReactNode; tone?: 'muted' | 'typed' | 'asked' | 'out' }) {
  return (
    <span
      className={cn(
        'rounded px-1.5 py-px text-[10px] font-medium tracking-wide uppercase',
        tone === 'typed' && 'bg-sky-500/15 text-sky-800 dark:text-sky-300',
        tone === 'asked' && 'bg-violet-500/15 text-violet-800 dark:text-violet-300',
        tone === 'out' && 'bg-amber-500/15 text-amber-800 dark:text-amber-300',
        tone === 'muted' && 'bg-muted text-muted-foreground',
      )}
    >
      {children}
    </span>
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
  const [drafts, setDrafts] = useState<Record<string, Editable & { set?: string }>>({})
  const [newQuery, setNewQuery] = useState<GoldQuery>(blank)
  const [checks, setChecks] = useState<Record<string, CheckResult>>({})
  const [busy, setBusy] = useState<string | null>(null) // id being checked, or 'all'
  const [saving, setSaving] = useState(false)
  const [kind, setKind] = useState<'all' | Kind>('all')
  const [scope, setScope] = useState<'all' | 'main' | 'out_of_scope'>('all')
  const [search, setSearch] = useState('')
  const [reviewFilter, setReviewFilter] = useState<'all' | 'reviewed' | 'unreviewed'>('all')
  const [editCypher, setEditCypher] = useState(false)

  const queries = useMemo(() => data?.queries ?? [], [data])
  const locked = (data?.evaluation_runs ?? 0) > 0
  const visible = queries.filter(
    (q) =>
      (kind === 'all' || q.kind === kind) &&
      (scope === 'all' || q.set === scope) &&
      (reviewFilter === 'all' || reviewed(drafts[q.id] ?? q) === (reviewFilter === 'reviewed')) &&
      (!search || `${q.id} ${label(q)} ${q.reference_cypher}`.toLowerCase().includes(search.toLowerCase())),
  )

  const selected = picked ?? queries[0]?.id ?? null
  const setSelected = (id: string) => {
    setPicked(id)
    setEditCypher(false)
  }

  const isNew = selected === NEW
  const saved = isNew ? newQuery : queries.find((q) => q.id === selected)
  const current: (Editable & { set?: string }) | undefined = saved && (drafts[saved.id] ?? pick(saved))
  const typed = saved?.mode === 'describe'
  const original = (id: string) => (id === NEW ? newQuery : queries.find((x) => x.id === id))
  const dirty = (id: string) => {
    const q = original(id)
    const d = drafts[id]
    return !!q && !!d && (differs(d, pick(q)) || (id === NEW && d.set !== q.set))
  }
  const check = saved ? checks[saved.id] : undefined
  const stale = (id: string) => {
    const c = checks[id]
    const o = original(id)
    const q = drafts[id] ?? (o && pick(o))
    return !!c && !!q && (c.cypher !== q.reference_cypher || c.compare !== q.compare || c.expected !== q.expected_supplier_ids.join(';'))
  }

  const edit = (patch: Partial<Editable & { set: string }>) => {
    if (!saved || !current) return
    setDrafts((d) => ({ ...d, [saved.id]: { ...current, ...patch } }))
  }

  const runCheck = async (id: string, q: Editable) => {
    const out = await checkQuery(q)
    setChecks((c) => ({ ...c, [id]: { ...out, cypher: q.reference_cypher, compare: q.compare, expected: q.expected_supplier_ids.join(';') } }))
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
    const typedQueries = queries.filter((q) => q.mode === 'describe')
    try {
      for (const q of typedQueries) {
        const out = await runCheck(q.id, drafts[q.id] ?? pick(q))
        failed += out.ok ? 0 : 1
      }
      if (failed) toast.warning(`${failed} typed question(s) need attention`)
      else toast.success(`All ${typedQueries.length} typed questions pass the check`)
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
        const set = current.set ?? 'main'
        const out = await send<{ query: GoldQuery; sha256: string }>('POST', '/gold', { ...current, set, sha256: data.sha256 })
        qc.setQueryData<GoldData>(['gold'], (d) => d && { ...d, sha256: out.sha256, queries: [...d.queries, out.query] })
        const kept = checks[NEW]
        forget(NEW)
        setNewQuery(blank())
        if (kept) setChecks((c) => ({ ...c, [out.query.id]: kept }))
        setSelected(out.query.id)
        toast.success(`${out.query.id} added to ${data.file}`)
      } catch (err) {
        toast.error('New question not added', { description: String((err as Error).message) })
      } finally {
        setSaving(false)
      }
      return
    }
    try {
      const out = await send<{ query: GoldQuery; sha256: string }>('PUT', `/gold/${encodeURIComponent(saved.id)}`, { ...current, sha256: data.sha256 })
      qc.setQueryData<GoldData>(['gold'], (d) => d && { ...d, sha256: out.sha256, queries: d.queries.map((q) => (q.id === saved.id ? out.query : q)) })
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
    if (!window.confirm(`Remove ${saved.id} from the gold set?\n\n"${label(saved)}"\n\nThe other ids stay as they are. Git keeps the old rows until you commit.`)) return
    const i = visible.findIndex((q) => q.id === saved.id)
    const next = visible[i + 1] ?? visible[i - 1]
    try {
      const out = await send<{ removed: string; sha256: string }>('DELETE', `/gold/${encodeURIComponent(saved.id)}`, { sha256: data.sha256 })
      qc.setQueryData<GoldData>(['gold'], (d) => d && { ...d, sha256: out.sha256, queries: d.queries.filter((q) => q.id !== out.removed) })
      forget(saved.id)
      if (next) setSelected(next.id)
      else setPicked(null)
      toast.success(`${out.removed} removed from ${data.file}`)
    } catch (err) {
      toast.error(`${saved.id} not removed`, { description: String((err as Error).message) })
    }
  }

  // Typed questions still need a passing, up-to-date check; the button runs it when needed.
  const canMarkReviewed = !!saved && !busy && (!typed || !!current?.reference_cypher.trim() || current?.compare === 'refusal')
  const markReviewed = async () => {
    if (!saved || !current || !canMarkReviewed) return
    if (typed && !(check?.ok && !stale(saved.id))) {
      setBusy(saved.id)
      try {
        const out = await runCheck(saved.id, current)
        if (!out.ok) {
          toast.error(`${saved.id} not marked reviewed`, { description: out.message })
          return
        }
      } catch (err) {
        toast.error('Check failed', { description: String((err as Error).message) })
        return
      } finally {
        setBusy(null)
      }
    }
    edit({ status: typed ? `checked against graph ${today()}; reviewed by the author ${today()}` : `kept 2026-12-02; reviewed by the author ${today()}` })
  }

  const move = (step: number) => {
    const i = visible.findIndex((q) => q.id === selected)
    const next = visible[Math.min(visible.length - 1, Math.max(0, (i < 0 ? 0 : i) + step))]
    if (next) setSelected(next.id)
  }

  const unsaved = queries.filter((q) => dirty(q.id)).length + (dirty(NEW) ? 1 : 0)
  const reviewedCount = queries.filter((q) => reviewed(q)).length
  const checkedOk = queries.filter((q) => checks[q.id]?.ok && !stale(q.id)).length
  const checkedBad = queries.filter((q) => checks[q.id] && !checks[q.id].ok && !stale(q.id)).length
  const count = (f: (q: GoldQuery) => boolean) => queries.filter(f).length

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (unsaved) e.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [unsaved])

  const newSet = (current?.set ?? 'main') as 'main' | 'out_of_scope'
  const setForEditor = isNew ? newSet : saved?.set
  const checkSuppliers = check && !stale(saved?.id ?? '') ? check.supplier_ids : []
  const canUseSuppliers =
    !!current && !locked && current.compare === 'set' && checkSuppliers.length > 0 && !same(checkSuppliers, current.expected_supplier_ids)

  return (
    <PageContainer className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1">
          <h1 className="flex items-center gap-2 text-xl font-semibold">
            <ListChecks className="size-5" /> Gold Set
          </h1>
          <p className="text-sm text-muted-foreground">
            The Risk Assessment gold set{data && <> in <code className="text-xs">{data.file}</code></>}: queries with items and the buyer's question,
            and typed questions with a reference query and the suppliers they should find. Saving writes to the CSV; commit it before the evaluation runs.
          </p>
        </div>
        {data && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
            <span>
              {queries.length} queries ({count((q) => q.kind === 'items_question')} items + question, {count((q) => q.kind === 'typed')} typed)
            </span>
            <span>{reviewedCount} reviewed</span>
            <span className="text-emerald-700 dark:text-emerald-400">{checkedOk} pass</span>
            {checkedBad > 0 && <span className="text-red-700 dark:text-red-400">{checkedBad} fail</span>}
            {unsaved > 0 && <span className="font-medium text-amber-700 dark:text-amber-400">{unsaved} unsaved</span>}
            {!locked && (
              <Button size="sm" variant="outline" onClick={onNew}>
                <Plus className="size-3.5" /> New typed question
              </Button>
            )}
            <Button size="sm" variant="outline" disabled={!!busy} onClick={onCheckAll}>
              {busy === 'all' ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />} Check all typed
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
              <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search id, item, question or Cypher" className="pl-8" />
            </div>
            <div className="grid grid-cols-3 gap-2">
              <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)} className={cn(fieldClass, 'py-1.5 text-xs')} aria-label="Kind filter">
                <option value="all">All kinds</option>
                {(Object.keys(KIND_LABEL) as Kind[]).map((k) => (
                  <option key={k} value={k}>
                    {KIND_LABEL[k]} ({count((q) => q.kind === k)})
                  </option>
                ))}
              </select>
              <select value={scope} onChange={(e) => setScope(e.target.value as typeof scope)} className={cn(fieldClass, 'py-1.5 text-xs')} aria-label="Scope filter">
                <option value="all">Any scope</option>
                <option value="main">In scope ({count((q) => q.set === 'main')})</option>
                <option value="out_of_scope">Out of scope ({count((q) => q.set === 'out_of_scope')})</option>
              </select>
              <select
                value={reviewFilter}
                onChange={(e) => setReviewFilter(e.target.value as typeof reviewFilter)}
                className={cn(fieldClass, 'py-1.5 text-xs')}
                aria-label="Review filter"
              >
                <option value="all">All</option>
                <option value="reviewed">Reviewed ({queries.filter((q) => reviewed(drafts[q.id] ?? q)).length})</option>
                <option value="unreviewed">Not reviewed ({queries.filter((q) => !reviewed(drafts[q.id] ?? q)).length})</option>
              </select>
            </div>
            <div className="max-h-[70vh] overflow-y-auto rounded-lg border">
              {visible.length === 0 && <div className="p-4 text-center text-sm text-muted-foreground">No queries match.</div>}
              {visible.map((q) => {
                const d = drafts[q.id] ?? q
                return (
                  <button
                    key={q.id}
                    onClick={() => setSelected(q.id)}
                    className={cn('flex w-full items-start gap-2 border-b px-3 py-2 text-left last:border-b-0 hover:bg-muted/50', q.id === selected && 'bg-muted')}
                  >
                    <span className="mt-1.5 flex shrink-0 items-center">
                      {busy === q.id ? (
                        <Loader2 className="size-2.5 animate-spin" />
                      ) : q.mode === 'describe' ? (
                        <CheckBadge check={checks[q.id]} stale={stale(q.id)} />
                      ) : (
                        <span className="size-2" />
                      )}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <span className="font-mono font-medium text-foreground">{q.id}</span>
                        {q.kind === 'typed' ? <Tag tone="typed">typed</Tag> : <Tag>{q.items.length === 1 ? '1 item' : `${q.items.length} items`}</Tag>}
                        {q.kind === 'items_question' && <Tag tone="asked">+ question</Tag>}
                        {q.set === 'out_of_scope' && <Tag tone="out">out of scope</Tag>}
                        {reviewed(d) && <CheckCircle2 className="size-3 text-emerald-600" aria-label="Reviewed" />}
                        {dirty(q.id) && <span className="ml-auto text-amber-600" title="Unsaved changes">●</span>}
                      </span>
                      <span className="line-clamp-2 text-sm">{label(q, drafts[q.id])}</span>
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
                <span className="font-mono text-lg font-semibold">{isNew ? 'New typed question' : saved.id}</span>
                {typed ? <Tag tone="typed">typed question</Tag> : <Tag>with items</Tag>}
                {saved.kind === 'items_question' && <Tag tone="asked">+ question</Tag>}
                {setForEditor === 'out_of_scope' && <Tag tone="out">out of scope</Tag>}
                <span className="text-xs text-muted-foreground">{isNew ? 'gets the next free id when you save' : `origin: ${saved.origin}`}</span>
                <div className="ml-auto flex items-center gap-1">
                  <Button size="icon" variant="ghost" className="size-8" onClick={() => move(-1)} aria-label="Previous query">
                    <ChevronUp className="size-4" />
                  </Button>
                  <Button size="icon" variant="ghost" className="size-8" onClick={() => move(1)} aria-label="Next query">
                    <ChevronDown className="size-4" />
                  </Button>
                </div>
              </div>

              {isNew && (
                <div>
                  <Label hint="in scope compares the candidates with the expected suppliers; out of scope expects a refusal">Scope</Label>
                  <select
                    value={newSet}
                    onChange={(e) =>
                      edit({ set: e.target.value, compare: e.target.value === 'out_of_scope' ? 'refusal' : 'set', expected_supplier_ids: [] })
                    }
                    className={cn(fieldClass, 'sm:w-64')}
                  >
                    <option value="main">In scope (next d.. id)</option>
                    <option value="out_of_scope">Out of scope (next o.. id)</option>
                  </select>
                </div>
              )}

              {typed ? (
                <div>
                  <Label>Question (sent as a typed question, describe mode)</Label>
                  <textarea
                    value={current.question}
                    disabled={locked}
                    onChange={(e) => edit({ question: e.target.value })}
                    rows={2}
                    className={cn(fieldClass, 'resize-y text-base')}
                  />
                </div>
              ) : (
                <div className="space-y-3">
                  {saved.kind === 'items_question' ? (
                    <div>
                      <Label hint="sent as the goal with these items; the items still find the suppliers">Question</Label>
                      <textarea
                        value={current.goal}
                        disabled={locked}
                        onChange={(e) => edit({ goal: e.target.value })}
                        rows={2}
                        className={cn(fieldClass, 'resize-y text-base')}
                      />
                    </div>
                  ) : null}
                  <div>
                  <Label>Items</Label>
                  <div className="overflow-x-auto rounded-md border">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                        <tr>
                          <th className="px-2 py-1.5 font-medium">#</th>
                          <th className="px-2 py-1.5 font-medium">Item</th>
                          <th className="px-2 py-1.5 font-medium">Source</th>
                          <th className="px-2 py-1.5 font-medium">Product</th>
                          <th className="px-2 py-1.5 font-medium">In scope</th>
                          <th className="px-2 py-1.5 font-medium">Notes</th>
                        </tr>
                      </thead>
                      <tbody>
                        {saved.items.map((it) => (
                          <tr key={it.n} className="border-t align-top">
                            <td className="px-2 py-1.5 font-mono text-xs">{it.n}</td>
                            <td className="px-2 py-1.5">{it.item_text}</td>
                            <td className="px-2 py-1.5 text-xs">{it.source}</td>
                            <td className="px-2 py-1.5 font-mono text-xs">{it.product_id || '—'}</td>
                            <td className="px-2 py-1.5 text-xs">{it.in_scope}</td>
                            <td className="px-2 py-1.5 text-xs text-muted-foreground">{it.n === '1' ? '' : it.notes}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Items and date are the agreed sample and are not edited here. Typed items are scored against{' '}
                    <code>expected_products.csv</code>; catalogue items match their own product.
                  </p>
                  </div>
                </div>
              )}

              <div className="grid gap-3 sm:grid-cols-[10rem_8rem_1fr]">
                <div>
                  <Label>As-of date</Label>
                  <Input type="date" value={current.as_of_date} disabled={locked || !typed} onChange={(e) => edit({ as_of_date: e.target.value })} />
                </div>
                <div>
                  <Label>Date</Label>
                  <select
                    value={current.date_mode}
                    disabled={locked || !typed}
                    onChange={(e) => edit({ date_mode: e.target.value as Editable['date_mode'] })}
                    className={fieldClass}
                  >
                    <option value="chosen">chosen</option>
                    <option value="random">random</option>
                  </select>
                </div>
                <div>
                  <Label>Why this date</Label>
                  <Input value={current.date_reason} disabled={locked || !typed} onChange={(e) => edit({ date_reason: e.target.value })} />
                </div>
              </div>

              {typed && (
                <>
                  <div>
                    <Label hint={COMPARE_HINT[current.compare]}>Compare</Label>
                    <div className="text-sm">{current.compare}</div>
                  </div>

                  <div>
                    <div className="flex items-center">
                      <Label hint={current.compare === 'refusal' ? 'optional proof query; must return n = 0' : 'must return item and supplier_id, like describe mode'}>
                        Reference Cypher
                      </Label>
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

                  {current.compare === 'set' && (
                    <div>
                      <div className="flex items-center">
                        <Label hint={`${current.expected_supplier_ids.length} supplier node(s)`}>Expected suppliers</Label>
                        {canUseSuppliers && (
                          <Button size="sm" variant="ghost" className="ml-auto h-6 text-xs" onClick={() => edit({ expected_supplier_ids: checkSuppliers })}>
                            Use the check's {checkSuppliers.length} supplier(s)
                          </Button>
                        )}
                      </div>
                      {current.expected_supplier_ids.length ? (
                        <div className="flex flex-wrap gap-1.5">
                          {current.expected_supplier_ids.map((sid) => (
                            <span
                              key={sid}
                              className={cn(
                                'rounded-md border px-2 py-0.5 font-mono text-xs',
                                check && !stale(saved.id) && !check.supplier_ids.includes(sid) && 'border-red-500/50 bg-red-500/10',
                              )}
                            >
                              {sid}
                            </span>
                          ))}
                        </div>
                      ) : (
                        <div className="rounded-md border border-dashed px-3 py-3 text-sm text-muted-foreground">
                          None yet. Run the check, read the rows, then use its suppliers.
                        </div>
                      )}
                    </div>
                  )}
                </>
              )}

              <div>
                <Label>Status</Label>
                <div className="flex flex-wrap gap-2">
                  <Input value={current.status} disabled={locked} onChange={(e) => edit({ status: e.target.value })} className="min-w-[240px] flex-1" />
                  {!locked && (
                    <Button
                      variant="outline"
                      disabled={!canMarkReviewed}
                      onClick={markReviewed}
                      title={typed ? 'Runs the check if needed; sets the status to reviewed today only if it passes' : 'Set the status to reviewed today'}
                    >
                      <CheckCircle2 className="size-4" /> Mark reviewed
                    </Button>
                  )}
                </div>
              </div>

              <div>
                <Label>Notes</Label>
                <Input value={current.notes} disabled={locked} onChange={(e) => edit({ notes: e.target.value })} />
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t pt-4">
                {typed && (
                  <Button onClick={onCheck} disabled={!!busy || (!current.reference_cypher.trim() && current.compare !== 'refusal')}>
                    {busy === saved.id ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4" />} Run check
                  </Button>
                )}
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

              {typed && check && (
                <div className="space-y-2">
                  <div
                    className={cn(
                      'flex items-center gap-2 rounded-md border px-3 py-2 text-sm',
                      stale(saved.id) ? 'border-amber-500/40 bg-amber-500/10' : check.ok ? 'border-emerald-500/40 bg-emerald-500/10' : 'border-red-500/40 bg-red-500/10',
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
