import { MessageSquare, Star } from 'lucide-react'
import { useEffect, useState } from 'react'
import { sendFeedback, sendInteraction } from '@/api/activity'
import { errorMessage } from '@/api/client'
import { BottomSheet } from '@/components/ui/BottomSheet'
import { PRIMARY_BUTTON } from '@/components/ui/button'
import { useToastStore } from '@/stores/toastStore'
import { DISLIKE_REASON_LABEL, type Article, type DislikeReason } from '@/types'

const REASONS = Object.keys(DISLIKE_REASON_LABEL) as DislikeReason[]

/**
 * 카드에 대한 의견을 받는다.
 * - "별로예요" 이유는 개인화 신호(POST /interactions, type=dislike)로 보낸다.
 * - 별점과 한마디는 요약 품질 피드백(POST /feedback)으로 보낸다.
 */
export function FeedbackSheet({
  open,
  article,
  onClose,
}: {
  open: boolean
  article: Article
  onClose: () => void
}) {
  const toast = useToastStore((s) => s.show)
  const [rating, setRating] = useState(0)
  const [comment, setComment] = useState('')
  const [sending, setSending] = useState(false)

  useEffect(() => {
    if (open) {
      setRating(0)
      setComment('')
    }
  }, [open, article.id])

  const dislike = (reasonCode: DislikeReason) => {
    sendInteraction({ newsCardId: article.id, type: 'dislike', reasonCode })
    toast('알려주셔서 고마워요. 비슷한 기사를 줄여볼게요')
    onClose()
  }

  const submit = async () => {
    if (rating === 0 || sending) return
    setSending(true)
    try {
      await sendFeedback(article.id, rating, comment)
      toast('평가를 보냈어요')
      onClose()
    } catch (e) {
      toast(errorMessage(e))
    } finally {
      setSending(false)
    }
  }

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="이 카드 어땠나요?"
      icon={<MessageSquare size={18} className="text-accent" />}
    >
      <h3 className="label mb-2.5 text-ink-dim">별로였다면 이유를 골라주세요</h3>
      <div className="mb-6 grid grid-cols-2 gap-2">
        {REASONS.map((reason) => (
          <button
            key={reason}
            type="button"
            onClick={() => dislike(reason)}
            className="rounded-card border border-line bg-surface-2 px-3 py-3 text-left text-aux font-semibold text-ink active:border-accent"
          >
            {DISLIKE_REASON_LABEL[reason]}
          </button>
        ))}
      </div>

      <h3 className="label mb-2.5 text-ink-dim">요약 평가</h3>
      <div className="mb-3 flex gap-1.5" role="radiogroup" aria-label="별점">
        {[1, 2, 3, 4, 5].map((n) => (
          <button
            key={n}
            type="button"
            role="radio"
            aria-checked={rating === n}
            aria-label={`${n}점`}
            onClick={() => setRating(n)}
            className="p-1 active:scale-90"
          >
            <Star size={28} strokeWidth={1.6} className={n <= rating ? 'fill-accent text-accent' : 'text-ink-dim'} />
          </button>
        ))}
      </div>
      <textarea
        value={comment}
        onChange={(e) => setComment(e.target.value)}
        maxLength={2000}
        rows={3}
        placeholder="한마디 남겨주세요 (선택)"
        className="mb-3 w-full resize-none rounded-card border border-line bg-surface-2 p-3 text-aux text-ink outline-none placeholder:text-ink-faint focus:border-accent"
      />
      <button
        type="button"
        disabled={rating === 0 || sending}
        onClick={() => void submit()}
        className={PRIMARY_BUTTON}
      >
        {sending ? '보내는 중…' : '평가 보내기'}
      </button>
    </BottomSheet>
  )
}
