import { useEffect } from 'react'
import { create } from 'zustand'
import { fetchCard } from '@/api/cards'
import type { ArticleDetail } from '@/types'

interface DetailState {
  details: Record<number, ArticleDetail>
  failed: Record<number, true>
  /** 카드 상세(영향·출처·용어)를 한 번만 받아 둔다 */
  load: (id: number) => Promise<void>
  reset: () => void
}

const inflight = new Set<number>()

export const useDetailStore = create<DetailState>()((set, get) => ({
  details: {},
  failed: {},
  load: async (id) => {
    if (get().details[id] || inflight.has(id)) return
    inflight.add(id)
    try {
      const detail = await fetchCard(id)
      set((s) => {
        const failed = { ...s.failed }
        delete failed[id]
        return { details: { ...s.details, [id]: detail }, failed }
      })
    } catch {
      set((s) => ({ failed: { ...s.failed, [id]: true } }))
    } finally {
      inflight.delete(id)
    }
  },
  reset: () => set({ details: {}, failed: {} }),
}))

/** 카드 상세를 구독한다. id 가 바뀌면 필요할 때만 불러온다 */
export function useArticleDetail(id: number | undefined): {
  detail: ArticleDetail | undefined
  failed: boolean
  retry: () => void
} {
  const detail = useDetailStore((s) => (id === undefined ? undefined : s.details[id]))
  const failed = useDetailStore((s) => (id === undefined ? false : Boolean(s.failed[id])))
  const load = useDetailStore((s) => s.load)

  useEffect(() => {
    if (id !== undefined) void load(id)
  }, [id, load])

  return { detail, failed, retry: () => id !== undefined && void load(id) }
}
