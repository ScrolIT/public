import { create } from 'zustand'
import { fetchCard, fetchFeed } from '@/api/cards'
import type { Article } from '@/types'

interface FeedState {
  items: Article[]
  /** 서버가 발급한 다음 페이지 커서 (opaque) */
  nextCursor: string | null
  hasNext: boolean
  status: 'idle' | 'loading' | 'error'
  index: number
  setIndex: (index: number) => void
  loadMore: () => Promise<void>
  /**
   * 피드에서 이 기사가 몇 번째인지 돌려준다.
   * 받아둔 목록에 없으면(공유 링크로 바로 들어온 경우) 맨 앞에 끼워 넣는다.
   */
  ensureArticle: (id: number) => Promise<number>
  reset: () => void
}

const INITIAL = { items: [], nextCursor: null, hasNext: true, status: 'idle' as const, index: 0 }

export const useFeedStore = create<FeedState>()((set, get) => ({
  ...INITIAL,
  setIndex: (index) => set({ index }),
  loadMore: async () => {
    const { status, hasNext, nextCursor } = get()
    if (status === 'loading' || !hasNext) return
    set({ status: 'loading' })
    try {
      const page = await fetchFeed(nextCursor)
      set((s) => {
        const seen = new Set(s.items.map((a) => a.id))
        return {
          items: [...s.items, ...page.items.filter((a) => !seen.has(a.id))],
          nextCursor: page.nextCursor,
          hasNext: page.hasNext,
          status: 'idle',
        }
      })
    } catch {
      set({ status: 'error' })
    }
  },
  ensureArticle: async (id) => {
    const at = get().items.findIndex((a) => a.id === id)
    if (at >= 0) return at
    const article = await fetchCard(id)
    set((s) => ({ items: [article, ...s.items.filter((a) => a.id !== id)] }))
    return 0
  },
  reset: () => set(INITIAL),
}))
