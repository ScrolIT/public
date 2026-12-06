import { create } from 'zustand'
import { setBookmark, setLike } from '@/api/cards'
import { errorMessage } from '@/api/client'
import { useToastStore } from '@/stores/toastStore'
import type { Article } from '@/types'

interface Override {
  isLiked?: boolean
  likeCount?: number
  isBookmarked?: boolean
}

interface EngagementState {
  /**
   * 서버 응답 이후 사용자가 바꾼 좋아요/북마크 상태.
   * 같은 카드가 홈·피드·보관함에 따로 들고 있는 값 위에 덮어써서 화면을 맞춘다.
   */
  overrides: Record<number, Override>
  toggleLike: (article: Article) => Promise<void>
  toggleBookmark: (article: Article) => Promise<void>
  reset: () => void
}

export const useEngagementStore = create<EngagementState>()((set, get) => {
  const patch = (id: number, next: Override) =>
    set((s) => ({ overrides: { ...s.overrides, [id]: { ...s.overrides[id], ...next } } }))

  return {
    overrides: {},
    toggleLike: async (article) => {
      const before = mergeEngagement(article, get().overrides[article.id])
      const on = !before.isLiked
      // 낙관적 반영 후 실패하면 되돌린다
      patch(article.id, { isLiked: on, likeCount: before.likeCount + (on ? 1 : -1) })
      try {
        await setLike(article.id, on)
      } catch (e) {
        patch(article.id, { isLiked: before.isLiked, likeCount: before.likeCount })
        useToastStore.getState().show(errorMessage(e))
      }
    },
    toggleBookmark: async (article) => {
      const before = mergeEngagement(article, get().overrides[article.id])
      const on = !before.isBookmarked
      patch(article.id, { isBookmarked: on })
      try {
        await setBookmark(article.id, on)
        useToastStore.getState().show(on ? '보관함에 저장했어요' : '보관함에서 뺐어요')
      } catch (e) {
        patch(article.id, { isBookmarked: before.isBookmarked })
        useToastStore.getState().show(errorMessage(e))
      }
    },
    reset: () => set({ overrides: {} }),
  }
})

function mergeEngagement(article: Article, override: Override | undefined) {
  return {
    isLiked: override?.isLiked ?? article.isLiked,
    likeCount: override?.likeCount ?? article.likeCount,
    isBookmarked: override?.isBookmarked ?? article.isBookmarked,
  }
}

/** 카드의 현재 좋아요/북마크 상태 */
export function useEngagement(article: Article) {
  const override = useEngagementStore((s) => s.overrides[article.id])
  return mergeEngagement(article, override)
}
