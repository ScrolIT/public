import { Bookmark, X } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useCallback, useEffect, useState } from 'react'
import { fetchBookmarks } from '@/api/cards'
import { errorMessage } from '@/api/client'
import { CategoryBadge } from '@/components/ui/Badge'
import { GHOST_BUTTON } from '@/components/ui/button'
import { NewsCard } from '@/features/feed/NewsCard'
import { ArticleSheets, type SheetState } from '@/features/feed/sheets/ArticleSheets'
import { timeAgo } from '@/lib/format'
import { useEngagementStore } from '@/stores/engagementStore'
import type { Article } from '@/types'

/** 보관함에서 기사를 탭하면 열리는 풀스크린 카드 뷰어 */
function ArticleViewer({ article, onClose }: { article: Article; onClose: () => void }) {
  const [sheet, setSheet] = useState<SheetState | null>(null)
  return (
    <motion.div
      className="absolute inset-0 z-40 bg-bg"
      initial={{ opacity: 0, scale: 1.03 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={{ opacity: 0, scale: 1.03 }}
      transition={{ duration: 0.2 }}
    >
      <NewsCard article={article} onOpenSheet={(kind, termId) => setSheet({ kind, termId })} />
      <button
        type="button"
        onClick={onClose}
        aria-label="닫기"
        className="absolute right-2.5 top-[max(12px,env(safe-area-inset-top))] z-30 grid size-11 place-items-center text-ink drop-shadow-[0_1px_3px_rgba(0,0,0,0.55)] active:scale-90"
      >
        <X size={24} strokeWidth={1.8} />
      </button>
      <ArticleSheets article={article} sheet={sheet} onClose={() => setSheet(null)} />
    </motion.div>
  )
}

/**
 * 보관함 = 서버의 북마크 목록(GET /me/bookmarks).
 * 좋아요한 기사 목록은 백엔드 API 가 없어 보여주지 않는다.
 */
export default function LibraryPage() {
  const [items, setItems] = useState<Article[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [hasNext, setHasNext] = useState(true)
  const [status, setStatus] = useState<'idle' | 'loading' | 'error'>('idle')
  const [errorText, setErrorText] = useState('')
  const [viewing, setViewing] = useState<Article | null>(null)
  const overrides = useEngagementStore((s) => s.overrides)

  const load = useCallback(async (from: string | null) => {
    setStatus('loading')
    try {
      const page = await fetchBookmarks(from)
      setItems((prev) => (from === null ? page.items : [...prev, ...page.items]))
      setCursor(page.nextCursor)
      setHasNext(page.hasNext)
      setStatus('idle')
    } catch (e) {
      setErrorText(errorMessage(e))
      setStatus('error')
    }
  }, [])

  useEffect(() => {
    void load(null)
  }, [load])

  // 이 화면에서 북마크를 해제한 카드는 바로 목록에서 뺀다
  const visible = items.filter((a) => overrides[a.id]?.isBookmarked !== false)

  return (
    <div className="relative h-full">
      <div className="h-full overflow-y-auto overscroll-contain px-4 pb-[calc(76px+env(safe-area-inset-bottom))] pt-[max(20px,env(safe-area-inset-top))]">
        <h1 className="mb-4 text-card font-bold tracking-tight">보관함</h1>

        {status === 'error' && items.length === 0 ? (
          <div className="flex flex-col items-center gap-3 py-20 text-center">
            <p className="text-body font-semibold text-ink">{errorText}</p>
            <button
              type="button"
              onClick={() => void load(null)}
              className={GHOST_BUTTON}
            >
              다시 시도
            </button>
          </div>
        ) : visible.length === 0 && status !== 'loading' ? (
          <div className="flex flex-col items-center gap-3 py-20 text-center">
            <span className="grid size-14 place-items-center rounded-card border border-line text-ink-dim">
              <Bookmark size={22} />
            </span>
            <p className="text-body font-semibold text-ink">아직 저장한 기사가 없어요</p>
            <p className="text-aux text-ink-dim">피드에서 저장 버튼을 눌러 모아두세요.</p>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            {visible.map((article) => (
              <motion.button
                key={article.id}
                type="button"
                whileTap={{ scale: 0.99 }}
                onClick={() => setViewing(article)}
                className="flex flex-col gap-1.5 rounded-card border border-line bg-surface p-3.5 text-left"
              >
                <div className="flex items-center gap-2.5">
                  <CategoryBadge category={article.category} />
                  <span className="text-meta text-ink-dim">{timeAgo(article.publishedAt)}</span>
                </div>
                <p className="line-clamp-2 text-body font-semibold leading-snug text-ink">
                  {article.title}
                </p>
                <p className="line-clamp-2 text-label leading-[1.6] text-ink-dim">{article.summary[0]}</p>
              </motion.button>
            ))}

            {status === 'loading' && (
              <p className="py-4 text-center text-aux text-ink-faint">불러오는 중…</p>
            )}
            {status !== 'loading' && hasNext && (
              <button
                type="button"
                onClick={() => void load(cursor)}
                className={`${GHOST_BUTTON} h-11 self-center px-8`}
              >
                더 보기
              </button>
            )}
          </div>
        )}
      </div>

      <AnimatePresence>
        {viewing && <ArticleViewer article={viewing} onClose={() => setViewing(null)} />}
      </AnimatePresence>
    </div>
  )
}
