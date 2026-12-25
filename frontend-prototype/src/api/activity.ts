import type { Category, CursorPage, DislikeReason, InteractionType, Term } from '@/types'
import { request } from './client'

interface InteractionBody {
  newsCardId: number
  type: InteractionType
  reasonCode?: DislikeReason
  dwellMs?: number
}

/**
 * 개인화 신호 기록. 실패해도 화면 흐름을 막지 않도록 에러를 삼킨다.
 * 페이지를 떠나는 순간에 보내는 경우가 있어 keepalive 를 켠다.
 */
export function sendInteraction(body: InteractionBody): void {
  request('/interactions', { method: 'POST', body, keepalive: true }).catch(() => {})
}

export function sendFeedback(newsCardId: number, rating: number, comment: string): Promise<{ id: number }> {
  return request('/feedback', {
    method: 'POST',
    body: { newsCardId, rating, comment: comment.trim() || undefined },
  })
}

export function searchTerms(q: string, category: Category | null): Promise<CursorPage<Term>> {
  return request('/terms', { query: { q: q.trim(), category } })
}
