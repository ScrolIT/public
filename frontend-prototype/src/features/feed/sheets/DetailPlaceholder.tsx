import { GHOST_BUTTON } from '@/components/ui/button'
import type { useArticleDetail } from '@/stores/detailStore'

export type DetailState = ReturnType<typeof useArticleDetail>

/** 상세를 아직 못 받았을 때 시트 본문 자리에 보여준다 */
export function DetailPlaceholder({ state }: { state: DetailState }) {
  if (state.failed) {
    return (
      <div className="flex flex-col items-center gap-3 py-8 text-center">
        <p className="text-aux text-ink-dim">내용을 불러오지 못했어요.</p>
        <button
          type="button"
          onClick={state.retry}
          className={GHOST_BUTTON}
        >
          다시 시도
        </button>
      </div>
    )
  }
  return <p className="py-8 text-center text-aux text-ink-faint">불러오는 중…</p>
}
