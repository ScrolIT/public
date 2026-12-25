import type { Article, ArticleDetail, Category, CursorPage, Source, Term, UserDomain, Verification } from '@/types'
import { request } from './client'

/** 백엔드 카드 응답. 프론트에서는 cardId 를 id 로 쓴다 */
interface CardDto {
  cardId: number
  category: Category
  title: string
  imageUrl: string | null
  summary: string[]
  verification: Verification
  publishedAt: string
  likeCount: number
  isLiked: boolean
  isBookmarked: boolean
}

interface CardDetailDto extends CardDto {
  impacts: Partial<Record<UserDomain, string>>
  sources: Source[]
  terms: Term[]
}

function toArticle({ cardId, ...rest }: CardDto): Article {
  return { id: cardId, ...rest }
}

function toPage(page: CursorPage<CardDto>): CursorPage<Article> {
  return { ...page, items: page.items.map(toArticle) }
}

export const FEED_PAGE_SIZE = 10

export async function fetchFeed(cursor: string | null, size = FEED_PAGE_SIZE): Promise<CursorPage<Article>> {
  return toPage(await request<CursorPage<CardDto>>('/feed', { query: { cursor, size } }))
}

export async function fetchCard(id: number): Promise<ArticleDetail> {
  const { cardId, ...rest } = await request<CardDetailDto>(`/cards/${id}`)
  return { id: cardId, ...rest }
}

export async function fetchBookmarks(cursor: string | null): Promise<CursorPage<Article>> {
  return toPage(await request<CursorPage<CardDto>>('/me/bookmarks', { query: { cursor } }))
}

export function setLike(id: number, on: boolean): Promise<void> {
  return request(`/cards/${id}/like`, { method: on ? 'POST' : 'DELETE' })
}

export function setBookmark(id: number, on: boolean): Promise<void> {
  return request(`/cards/${id}/bookmark`, { method: on ? 'POST' : 'DELETE' })
}
