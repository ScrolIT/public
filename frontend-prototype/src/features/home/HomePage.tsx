import { motion } from 'motion/react'
import { useEffect, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { GHOST_BUTTON } from '@/components/ui/button'
import { Wordmark } from '@/components/ui/Wordmark'
import { issueDate, timeAgo } from '@/lib/format'
import { useFeedStore } from '@/stores/feedStore'
import { CATEGORY_LABEL, type Article } from '@/types'

/**
 * 메인은 하나의 리스트로 정리한다.
 *
 * 구조: 날짜와 제목 → 톱기사 카드 하나를 크게 → "이어서 읽기" 아래 같은 모양의 카드 목록
 * 기사마다 카드로 나눠 경계를 분명히 하고, 포인트 색은 톱기사 라벨과 테두리에만 쓴다.
 */

function Meta({ article, accent }: { article: Article; accent?: boolean }) {
  return (
    <span className="flex items-center gap-2 text-label">
      <span className={`font-semibold ${accent ? 'text-accent' : 'text-ivory'}`}>
        {CATEGORY_LABEL[article.category] ?? article.category}
      </span>
      <span className="text-ink-dim">{timeAgo(article.publishedAt)}</span>
    </span>
  )
}

function LeadStory({ article, onOpen }: { article: Article; onOpen: () => void }) {
  return (
    <motion.button
      type="button"
      whileTap={{ scale: 0.99 }}
      onClick={onOpen}
      className="w-full rounded-sheet border border-accent/35 bg-surface p-5 text-left"
    >
      <Meta article={article} accent />
      <h2 className="mt-2.5 text-card font-bold leading-[1.4] tracking-[-0.01em] text-ink">
        {article.title}
      </h2>
      <p className="mt-3 line-clamp-2 text-aux leading-[1.7] text-ink-dim">{article.summary[0]}</p>
    </motion.button>
  )
}

function StoryRow({ article, onOpen }: { article: Article; onOpen: () => void }) {
  return (
    <motion.button
      type="button"
      whileTap={{ scale: 0.99 }}
      onClick={onOpen}
      className="w-full rounded-sheet border border-line bg-surface p-4 text-left"
    >
      <Meta article={article} />
      <h3 className="mt-2 line-clamp-2 text-body font-semibold leading-[1.55] text-ink">
        {article.title}
      </h3>
      <p className="mt-1.5 line-clamp-1 text-aux text-ink-dim">{article.summary[0]}</p>
    </motion.button>
  )
}

function HomeMessage({ children, onRetry }: { children: ReactNode; onRetry?: () => void }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-8 pb-20 text-center">
      <p className="text-body font-semibold text-ink-dim">{children}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={GHOST_BUTTON}>
          다시 시도
        </button>
      )}
    </div>
  )
}

export default function HomePage() {
  const navigate = useNavigate()
  const items = useFeedStore((s) => s.items)
  const status = useFeedStore((s) => s.status)
  const hasNext = useFeedStore((s) => s.hasNext)
  const loadMore = useFeedStore((s) => s.loadMore)

  // 홈은 개인화 피드를 그대로 보여준다. 피드로 들어가면 같은 목록을 이어서 본다
  useEffect(() => {
    if (useFeedStore.getState().items.length === 0) void loadMore()
  }, [loadMore])

  const open = (id: number) => navigate(`/feed/${id}`)

  const header = (
    <header className="flex flex-none items-center px-5 pb-2 pt-[max(16px,env(safe-area-inset-top))]">
      <Wordmark size={17} phase="revealed" />
    </header>
  )

  if (items.length === 0) {
    return (
      <div className="flex h-full flex-col">
        {header}
        {status === 'error' ? (
          <HomeMessage onRetry={() => void loadMore()}>기사를 불러오지 못했어요.</HomeMessage>
        ) : hasNext ? (
          <HomeMessage>오늘의 IT 뉴스를 불러오는 중</HomeMessage>
        ) : (
          <HomeMessage>아직 발행된 기사가 없어요. 조금 뒤에 다시 와 주세요.</HomeMessage>
        )}
      </div>
    )
  }

  const [lead, ...rest] = items

  return (
    <div className="flex h-full flex-col">
      {header}

      <div className="scrollbar-none flex-1 overflow-y-auto overscroll-contain px-5 pb-[calc(80px+env(safe-area-inset-bottom))]">
        <div className="pb-6 pt-5">
          <p className="text-label text-ink-dim">{issueDate(new Date().toISOString())}</p>
          <h1 className="mt-1.5 text-hero font-bold tracking-[-0.02em]">오늘의 IT 뉴스</h1>
        </div>

        <LeadStory article={lead} onOpen={() => open(lead.id)} />

        {rest.length > 0 && (
          <section className="pt-8">
            <h2 className="mb-3 text-head font-semibold">이어서 읽기</h2>
            <div className="flex flex-col gap-2.5">
              {rest.map((a) => (
                <StoryRow key={a.id} article={a} onOpen={() => open(a.id)} />
              ))}
            </div>
          </section>
        )}

        {hasNext && (
          <div className="flex justify-center pt-6">
            <button
              type="button"
              disabled={status === 'loading'}
              onClick={() => void loadMore()}
              className={GHOST_BUTTON}
            >
              {status === 'loading' ? '불러오는 중…' : '더 보기'}
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
