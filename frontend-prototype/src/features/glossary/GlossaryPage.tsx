import { ChevronDown, Search } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useState } from 'react'
import { searchTerms } from '@/api/activity'
import { errorMessage } from '@/api/client'
import { chip } from '@/components/ui/button'
import { CATEGORY_LABEL, type Category, type Term } from '@/types'

const CATEGORIES = Object.keys(CATEGORY_LABEL) as Category[]

/** 타이핑이 멈춘 뒤에만 검색한다 */
const SEARCH_DELAY_MS = 250

function TermRow({ term }: { term: Term }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="overflow-hidden rounded-card border border-line bg-surface">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-3 p-4 text-left"
      >
        <div className="min-w-0 flex-1">
          <p className="text-body font-semibold text-ink">{term.name}</p>
          <p className="label mt-1 text-ink-dim">{CATEGORY_LABEL[term.category] ?? term.category}</p>
        </div>
        <motion.span animate={{ rotate: open ? 180 : 0 }} className="text-ink-dim">
          <ChevronDown size={18} />
        </motion.span>
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.22, ease: 'easeInOut' }}
          >
            <div className="px-4 pb-4">
              <p className="text-aux leading-[1.7] text-ink/80">{term.definition}</p>
              {term.example && (
                <p className="mt-2.5 rounded-chip border border-line bg-black/40 px-3 py-2.5 text-aux leading-relaxed text-ink-dim">
                  {term.example}
                </p>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

export default function GlossaryPage() {
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState<Category | null>(null)
  const [terms, setTerms] = useState<Term[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  // 서버 검색(GET /terms?q=&category=). 늦게 도착한 이전 응답은 버린다
  useEffect(() => {
    let cancelled = false
    const t = setTimeout(() => {
      searchTerms(query, category)
        .then((page) => {
          if (cancelled) return
          setTerms(page.items)
          setError(null)
        })
        .catch((e) => {
          if (!cancelled) setError(errorMessage(e))
        })
    }, query ? SEARCH_DELAY_MS : 0)
    return () => {
      cancelled = true
      clearTimeout(t)
    }
  }, [query, category])

  return (
    <div className="h-full overflow-y-auto overscroll-contain px-4 pb-[calc(76px+env(safe-area-inset-bottom))] pt-[max(20px,env(safe-area-inset-top))]">
      <h1 className="text-card font-bold tracking-tight">용어 사전</h1>
      <p className="mb-4 mt-1 text-aux text-ink-dim">어려운 IT 용어를 쉬운 말로 풀었어요.</p>

      <div className="mb-3 flex items-center gap-2.5 rounded-card border border-line bg-surface px-4 focus-within:border-accent">
        <Search size={17} className="shrink-0 text-ink-dim" />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="용어 검색 (예: RAG, 패스키)"
          className="h-12 w-full bg-transparent text-body font-medium outline-none placeholder:text-ink-dim"
        />
      </div>

      <div className="scrollbar-none -mx-4 mb-4 flex gap-2 overflow-x-auto px-4 py-1">
        {[null, ...CATEGORIES].map((c) => (
          <button
            key={c ?? 'all'}
            type="button"
            onClick={() => setCategory(c)}
            className={`shrink-0 px-3 py-1.5 ${chip(category === c)}`}
          >
            {c ? CATEGORY_LABEL[c] : '전체'}
          </button>
        ))}
      </div>

      {error ? (
        <p className="py-16 text-center text-aux text-ink-dim">{error}</p>
      ) : terms === null ? (
        <p className="py-16 text-center text-aux text-ink-faint">불러오는 중…</p>
      ) : terms.length === 0 ? (
        <p className="py-16 text-center text-aux text-ink-dim">검색 결과가 없어요.</p>
      ) : (
        <div className="flex flex-col gap-2.5">
          {terms.map((term) => (
            <TermRow key={term.id} term={term} />
          ))}
        </div>
      )}
    </div>
  )
}
