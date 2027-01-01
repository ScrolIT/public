import { Bookmark, Heart, Send, ThumbsDown } from 'lucide-react'
import { motion } from 'motion/react'
import type { ReactNode } from 'react'
import { formatCount } from '@/lib/format'
import { shareArticle } from '@/lib/share'
import { useEngagement, useEngagementStore } from '@/stores/engagementStore'
import type { Article } from '@/types'
import type { SheetKind } from './sheets/ArticleSheets'

function BarButton({ children, label, onClick }: { children: ReactNode; label: string; onClick: () => void }) {
  return (
    <motion.button
      type="button"
      aria-label={label}
      whileTap={{ scale: 0.82 }}
      transition={{ type: 'spring', stiffness: 520, damping: 24 }}
      onClick={onClick}
      className="flex items-center gap-1.5 text-ink"
    >
      {children}
    </motion.button>
  )
}

/** 카드 하단의 가로 액션 바 */
export function ActionBar({
  article,
  onOpenSheet,
}: {
  article: Article
  onOpenSheet: (kind: SheetKind) => void
}) {
  const { isLiked: liked, isBookmarked: bookmarked, likeCount } = useEngagement(article)
  const toggleLike = useEngagementStore((s) => s.toggleLike)
  const toggleBookmark = useEngagementStore((s) => s.toggleBookmark)

  return (
    <div
      className="flex items-center gap-5 border-t border-line py-4"
      onPointerDown={(e) => e.stopPropagation()}
      onPointerUp={(e) => e.stopPropagation()}
    >
      <BarButton label="좋아요" onClick={() => void toggleLike(article)}>
        <motion.span
          key={liked ? 'liked' : 'unliked'}
          initial={{ scale: liked ? 0.4 : 1 }}
          animate={{ scale: 1 }}
          transition={{ type: 'spring', stiffness: 600, damping: 16 }}
          className="block"
        >
          <Heart size={22} strokeWidth={1.6} className={liked ? 'fill-accent text-accent' : ''} />
        </motion.span>
        <span className="text-aux font-medium tabular-nums">{formatCount(likeCount)}</span>
      </BarButton>

      <BarButton label="저장" onClick={() => void toggleBookmark(article)}>
        <motion.span
          key={bookmarked ? 'on' : 'off'}
          initial={{ scale: bookmarked ? 0.4 : 1 }}
          animate={{ scale: 1 }}
          transition={{ type: 'spring', stiffness: 600, damping: 16 }}
          className="block"
        >
          <Bookmark size={21} strokeWidth={1.6} className={bookmarked ? 'fill-ink' : ''} />
        </motion.span>
      </BarButton>

      <BarButton label="공유" onClick={() => void shareArticle(article)}>
        <Send size={20} strokeWidth={1.6} />
      </BarButton>

      <BarButton label="별로예요" onClick={() => onOpenSheet('feedback')}>
        <ThumbsDown size={19} strokeWidth={1.6} />
      </BarButton>
    </div>
  )
}
