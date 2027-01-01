import { MessageCircleQuestion, ShieldCheck, Zap } from 'lucide-react'
import { motion, useMotionValue, useTransform, type MotionValue } from 'motion/react'
import { useRef, useState, type ReactNode } from 'react'
import { CategoryBadge } from '@/components/ui/Badge'
import { timeAgo } from '@/lib/format'
import { renderSummaryLine } from '@/lib/summary'
import { useArticleDetail } from '@/stores/detailStore'
import { useEngagement, useEngagementStore } from '@/stores/engagementStore'
import { useUserStore } from '@/stores/userStore'
import { DOMAIN_LABEL, type Article } from '@/types'
import { ActionBar } from './ActionBar'
import { HeartBurst, type Burst } from './HeartBurst'
import type { SheetKind } from './sheets/ArticleSheets'

const contentVariants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.06, delayChildren: 0.05 } },
}

const itemVariants = {
  hidden: { opacity: 0, y: 16 },
  show: { opacity: 1, y: 0, transition: { type: 'spring' as const, stiffness: 320, damping: 30 } },
}

interface NewsCardProps {
  article: Article
  onOpenSheet: (kind: SheetKind, termId?: number) => void
  /** 피드 안에서의 위치. 오른쪽 위에 "3 / 12" 로 보여준다 (단일 뷰어에선 생략) */
  position?: { index: number; total: number; hasMore: boolean }
  /** 아래로 넘기면 나올 기사 제목. 마지막 카드거나 단일 뷰어면 생략 */
  nextTitle?: string
  /** 피드 트랙의 y 모션값 — 드래그 진행률 연동 연출용 (단일 뷰어에선 생략) */
  trackY?: MotionValue<number>
  /** 피드에서 이 카드가 놓인 슬롯 인덱스 */
  slot?: number
  /** 뷰포트(카드 1장) 높이 캐시 */
  viewportRef?: { current: number }
}

/** 요약 아래의 "내 영향" · "용어 풀이" 바로가기 타일 */
function SheetTile({
  icon,
  title,
  caption,
  highlighted,
  onClick,
}: {
  icon: ReactNode
  title: string
  caption: string
  highlighted?: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation()
        onClick()
      }}
      className={`flex items-start gap-3 rounded-card border px-4 py-4 text-left backdrop-blur-md transition active:scale-[0.98] ${
        highlighted ? 'border-accent/70 bg-accent/[0.06]' : 'border-line bg-white/[0.03]'
      }`}
    >
      <span className={`mt-0.5 ${highlighted ? 'text-accent' : 'text-ink'}`}>{icon}</span>
      <span className="min-w-0">
        <span className={`block text-body font-semibold ${highlighted ? 'text-accent' : 'text-ink'}`}>
          {title}
        </span>
        <span className="mt-1 block truncate text-label text-ink-dim">{caption}</span>
      </span>
    </button>
  )
}

export function NewsCard({ article, onOpenSheet, position, nextTitle, trackY, slot, viewportRef }: NewsCardProps) {
  const [bursts, setBursts] = useState<Burst[]>([])

  const rootRef = useRef<HTMLDivElement | null>(null)
  const lastTapAt = useRef(0)
  const downPos = useRef<{ x: number; y: number } | null>(null)
  const burstId = useRef(0)

  const { isLiked: liked } = useEngagement(article)
  const toggleLike = useEngagementStore((s) => s.toggleLike)
  const domain = useUserStore((s) => s.domain)
  // 현재 카드 ±1장만 렌더되므로 상세(영향·용어)도 그만큼만 미리 받는다
  const { detail } = useArticleDetail(article.id)

  // ── 드래그 진행률 연동 연출 ──────────────────────────
  const zeroY = useMotionValue(0)
  const inFeed = trackY != null && slot != null
  const viewportH = () => viewportRef?.current || window.innerHeight
  const screenPos = useTransform(trackY ?? zeroY, (v) => (inFeed ? slot * viewportH() + v : 0))
  /** 0(안착) → 1(한 화면만큼 벗어남) */
  const progress = useTransform(screenPos, (p) => Math.min(Math.abs(p) / viewportH(), 1))
  const dimOpacity = useTransform(progress, (t) => t * 0.7)
  const contentY = useTransform(progress, (t) => t * 28)
  const contentOpacity = useTransform(progress, (t) => 1 - t * 0.9)

  const handlePointerDown = (e: React.PointerEvent) => {
    downPos.current = { x: e.clientX, y: e.clientY }
  }

  const handlePointerUp = (e: React.PointerEvent) => {
    const down = downPos.current
    downPos.current = null
    if (!down) return
    if (Math.hypot(e.clientX - down.x, e.clientY - down.y) > 12) return

    const now = performance.now()
    if (now - lastTapAt.current < 320) {
      lastTapAt.current = 0
      const rect = rootRef.current?.getBoundingClientRect()
      if (!rect) return
      if (!liked) void toggleLike(article)
      setBursts((prev) => [
        ...prev,
        {
          id: burstId.current++,
          x: e.clientX - rect.left,
          y: e.clientY - rect.top,
          rotate: Math.random() * 24 - 12,
        },
      ])
    } else {
      lastTapAt.current = now
    }
  }

  return (
    <div
      ref={rootRef}
      className="relative h-full w-full overflow-hidden bg-bg"
      onPointerDown={handlePointerDown}
      onPointerUp={handlePointerUp}
    >
      {position && (
        <p className="absolute right-5 top-[max(24px,calc(env(safe-area-inset-top)+12px))] z-10 text-aux tabular-nums text-ink-dim">
          <span className="font-semibold text-ink">{position.index + 1}</span> / {position.total}
          {position.hasMore ? '+' : ''}
        </p>
      )}

      <motion.div
        style={{ y: contentY, opacity: contentOpacity }}
        className="flex h-full flex-col px-5 pb-[max(10px,env(safe-area-inset-bottom))] pt-[max(76px,calc(env(safe-area-inset-top)+64px))]"
      >
        <motion.div
          variants={contentVariants}
          initial="hidden"
          animate="show"
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          {/* 본문은 남는 높이의 가운데에, 바로가기 타일은 하단 바 바로 위에 둔다 */}
          <div className="my-auto py-4">
            <motion.div variants={itemVariants} className="mb-3 flex flex-wrap items-center gap-3">
              <CategoryBadge category={article.category} />
              <span className="text-label text-ink-dim">{timeAgo(article.publishedAt)}</span>
              {article.verification !== 'unverified' && (
                <span className="flex items-center gap-1 text-label text-ink-dim">
                  <ShieldCheck size={12} strokeWidth={2} />
                  {article.verification === 'verified' ? '검증됨' : '부분 검증'}
                </span>
              )}
            </motion.div>

            <motion.h2
              variants={itemVariants}
              className="text-hero font-bold leading-[1.35] tracking-[-0.02em] text-ink"
            >
              {article.title}
            </motion.h2>

            <ol className="mt-6 flex flex-col gap-5 border-t border-line pt-6">
              {article.summary.map((line, i) => (
                <motion.li
                  key={i}
                  variants={itemVariants}
                  className="flex items-start gap-3.5"
                >
                  <span className="mt-[9px] size-[5px] shrink-0 bg-accent" />
                  <p className="text-body leading-[1.75] text-ink/90">
                    {renderSummaryLine(line, detail?.terms ?? [], (termId) => onOpenSheet('glossary', termId))}
                  </p>
                </motion.li>
              ))}
            </ol>
          </div>

          <motion.div variants={itemVariants} className="mb-4 grid grid-cols-2 gap-2.5">
            <SheetTile
              highlighted
              icon={<Zap size={18} strokeWidth={1.7} />}
              title="내 영향"
              caption={`${DOMAIN_LABEL[domain]} 기준`}
              onClick={() => onOpenSheet('impact')}
            />
            <SheetTile
              icon={<MessageCircleQuestion size={18} strokeWidth={1.7} />}
              title="용어 풀이"
              caption={detail ? `이 기사 ${detail.terms.length}개` : '불러오는 중'}
              onClick={() => onOpenSheet('glossary')}
            />
          </motion.div>
        </motion.div>

        <ActionBar article={article} onOpenSheet={onOpenSheet} />

        {nextTitle && (
          <p className="flex gap-3 pb-1 text-label text-ink-faint">
            <span className="shrink-0 font-semibold">다음</span>
            <span className="truncate">{nextTitle}</span>
          </p>
        )}
      </motion.div>

      {inFeed && (
        <motion.div
          className="pointer-events-none absolute inset-0 z-[25] bg-black"
          style={{ opacity: dimOpacity }}
        />
      )}

      {bursts.map((burst) => (
        <HeartBurst
          key={burst.id}
          burst={burst}
          onDone={(id) => setBursts((prev) => prev.filter((b) => b.id !== id))}
        />
      ))}
    </div>
  )
}
