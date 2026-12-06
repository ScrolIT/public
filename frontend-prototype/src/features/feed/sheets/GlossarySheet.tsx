import { BookOpen } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { BottomSheet } from '@/components/ui/BottomSheet'
import { CATEGORY_LABEL, type Term } from '@/types'
import { DetailPlaceholder, type DetailState } from './DetailPlaceholder'

function TermBlock({ term, highlighted }: { term: Term; highlighted: boolean }) {
  const ref = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (highlighted) {
      // 시트 등장 애니메이션이 끝난 뒤 스크롤
      const t = setTimeout(() => ref.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 250)
      return () => clearTimeout(t)
    }
  }, [highlighted])

  return (
    <div
      ref={ref}
      className={`scroll-mt-2 rounded-card border p-4 transition-colors ${
        highlighted ? 'border-accent bg-accent/8' : 'border-line bg-surface-2'
      }`}
    >
      <div className="mb-1.5 flex items-center gap-2">
        <h3 className="text-body font-semibold text-accent">{term.name}</h3>
        <span className="rounded-chip border border-line px-1.5 py-0.5 text-meta font-semibold text-ink-dim">
          {CATEGORY_LABEL[term.category] ?? term.category}
        </span>
      </div>
      <p className="text-aux leading-[1.7] text-ink/85">{term.definition}</p>
      {term.example && (
        <p className="mt-2.5 rounded-chip border border-line bg-black/40 px-3 py-2.5 text-aux leading-relaxed text-ink-dim">
          💡 {term.example}
        </p>
      )}
    </div>
  )
}

export function GlossarySheet({
  open,
  detail: state,
  focusTermId,
  onClose,
}: {
  open: boolean
  detail: DetailState
  focusTermId?: number
  onClose: () => void
}) {
  const terms = state.detail?.terms ?? []

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="쉬운 용어 사전"
      icon={<BookOpen size={18} className="text-accent" />}
    >
      {!state.detail ? (
        <DetailPlaceholder state={state} />
      ) : terms.length === 0 ? (
        <p className="py-8 text-center text-aux text-ink-faint">이 기사에는 등록된 전문 용어가 없어요.</p>
      ) : (
        <div className="flex flex-col gap-2.5">
          {terms.map((term) => (
            <TermBlock key={term.id} term={term} highlighted={open && term.id === focusTermId} />
          ))}
        </div>
      )}
      <p className="mt-4 text-label leading-relaxed text-ink-faint">
        요약 속 <span className="text-accent underline decoration-dotted underline-offset-2">초록 점선 용어</span>를
        탭해도 바로 열려요. 전체 용어는 용어사전 탭에서 볼 수 있어요.
      </p>
    </BottomSheet>
  )
}
