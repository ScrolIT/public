import { ChevronLeft } from 'lucide-react'
import { motion } from 'motion/react'
import { useEffect, useState, type ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router'
import { GHOST_BUTTON } from '@/components/ui/button'
import { Wordmark } from '@/components/ui/Wordmark'
import { useFeedStore } from '@/stores/feedStore'
import { NewsCard } from './NewsCard'
import { ArticleSheets, type SheetKind, type SheetState } from './sheets/ArticleSheets'
import { useDwellTracking } from './useDwellTracking'
import { useVerticalFeed } from './useVerticalFeed'

function FeedSkeleton() {
  return (
    <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-4 bg-bg">
      <motion.div
        animate={{ opacity: [0.35, 1, 0.35] }}
        transition={{ duration: 1.4, repeat: Infinity, ease: 'easeInOut' }}
      >
        <Wordmark size={30} phase="revealed" />
      </motion.div>
      <p className="text-label font-semibold text-ink-dim">오늘의 IT 뉴스를 불러오는 중</p>
    </div>
  )
}

function FeedMessage({ children, onRetry }: { children: ReactNode; onRetry?: () => void }) {
  return (
    <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-4 bg-bg px-8 text-center">
      <p className="text-body font-semibold text-ink-dim">{children}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className={GHOST_BUTTON}
        >
          다시 시도
        </button>
      )}
    </div>
  )
}

function BackButton() {
  const navigate = useNavigate()
  return (
    <button
      type="button"
      onClick={() => navigate(-1)}
      aria-label="뒤로"
      className="absolute left-2.5 top-[max(12px,env(safe-area-inset-top))] z-30 grid size-11 place-items-center text-ink active:scale-90"
    >
      <ChevronLeft size={25} strokeWidth={1.8} />
    </button>
  )
}

/**
 * 진입한 기사를 피드 목록에서 찾아 그 자리부터 연다.
 * 홈에서 들어오면 이미 받아둔 목록을 그대로 이어 쓰고,
 * 공유 링크로 바로 들어오면 첫 페이지를 받은 뒤 그 기사를 맨 앞에 끼운다.
 */
export default function FeedPage() {
  const { articleId } = useParams<{ articleId: string }>()
  const [start, setStart] = useState<{ index: number } | { error: true } | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    setStart(null)
    void (async () => {
      const store = useFeedStore.getState()
      if (store.items.length === 0) await store.loadMore()
      const target = Number(articleId)
      try {
        const index = Number.isInteger(target) ? await useFeedStore.getState().ensureArticle(target) : 0
        if (!cancelled) setStart({ index })
      } catch {
        // 지워진 기사 등으로 못 찾으면 피드 처음부터 연다
        if (!cancelled) setStart(useFeedStore.getState().items.length > 0 ? { index: 0 } : { error: true })
      }
    })()
    return () => {
      cancelled = true
    }
  }, [articleId, attempt])

  return (
    <div className="relative h-full overflow-hidden bg-bg">
      <BackButton />
      {start === null ? (
        <FeedSkeleton />
      ) : 'error' in start ? (
        <FeedMessage onRetry={() => setAttempt((n) => n + 1)}>피드를 불러오지 못했어요.</FeedMessage>
      ) : (
        <FeedView key={articleId} initialIndex={start.index} />
      )}
    </div>
  )
}

function FeedView({ initialIndex }: { initialIndex: number }) {
  const items = useFeedStore((s) => s.items)
  const status = useFeedStore((s) => s.status)
  const hasNext = useFeedStore((s) => s.hasNext)
  const setStoreIndex = useFeedStore((s) => s.setIndex)
  const loadMore = useFeedStore((s) => s.loadMore)

  const [sheet, setSheet] = useState<SheetState | null>(null)
  const locked = sheet !== null

  const feed = useVerticalFeed({
    count: items.length,
    locked,
    initialIndex,
    onIndexChange: setStoreIndex,
  })

  // 끝에서 3장 남으면 다음 페이지 프리페치 (무한 피드)
  useEffect(() => {
    if (hasNext && status === 'idle' && items.length - feed.index <= 3) void loadMore()
  }, [feed.index, items.length, hasNext, status, loadMore])

  const current = items[feed.index]
  useDwellTracking(current?.id)

  const openSheet = (kind: SheetKind, termId?: number) => setSheet({ kind, termId })

  if (items.length === 0) {
    return <FeedMessage>아직 볼 수 있는 기사가 없어요. 조금 뒤에 다시 와 주세요.</FeedMessage>
  }

  return (
    <>
      <div
        ref={feed.containerRef}
        className="h-full touch-none select-none overflow-hidden"
        onWheel={feed.onWheel}
      >
        <motion.div
          className="relative h-full"
          style={{ y: feed.y }}
          onPanStart={feed.onPanStart}
          onPan={feed.onPan}
          onPanEnd={feed.onPanEnd}
        >
          {items.map((article, i) => {
            // 가상화: 현재 카드 ±1장만 렌더
            if (Math.abs(i - feed.index) > 1) return null
            return (
              <div
                key={article.id}
                className="absolute inset-x-0 h-full"
                style={{ top: `${i * 100}%` }}
              >
                <NewsCard
                  article={article}
                  onOpenSheet={openSheet}
                  position={{ index: i, total: items.length, hasMore: hasNext }}
                  nextTitle={items[i + 1]?.title}
                  trackY={feed.y}
                  slot={i}
                  viewportRef={feed.viewportRef}
                />
              </div>
            )
          })}
        </motion.div>
      </div>

      {/* 마지막 카드까지 봤을 때 */}
      {!hasNext && feed.index === items.length - 1 && (
        <p className="pointer-events-none absolute inset-x-0 top-[max(20px,env(safe-area-inset-top))] z-20 text-center text-label font-semibold text-ink-dim">
          오늘의 기사를 모두 봤어요
        </p>
      )}

      <ArticleSheets article={current} sheet={sheet} onClose={() => setSheet(null)} />
    </>
  )
}
