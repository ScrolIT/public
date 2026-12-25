import type { IncomingMessage, ServerResponse } from 'node:http'
import type { Plugin } from 'vite'
import fixtures from './fixtures.json' with { type: 'json' }

/**
 * `npm run dev:mock` 전용 가짜 백엔드.
 * DB에 카드가 없어도 피드·상세·시트 화면을 볼 수 있도록 /api/v1 을 개발 서버 안에서 직접 응답한다.
 * 상태(좋아요·북마크·프로필)는 메모리에만 있어서 개발 서버를 다시 켜면 처음으로 돌아간다.
 * 응답 모양은 docs/api-spec.md 를 따른다.
 */

type Fixture = (typeof fixtures.cards)[number]

const PAGE_SIZE = 10
const DOMAIN_NAME = { developer: '개발자', it_professional: '비개발 IT 직군', student: '학생·취준생' }

const liked = new Set<number>()
const bookmarked = new Set<number>()
let me = {
  id: 1,
  email: 'mock@scrolit.dev',
  nickname: '목업 사용자',
  userDomain: { code: 'student', name: DOMAIN_NAME.student, summaryDepth: 'basic' },
  categoryPrefs: [] as { categoryCode: string; weight: number }[],
  createdAt: new Date().toISOString(),
}

function toCard({ cardId, category, title, imageUrl, summary, verification, publishedAt, likeCount }: Fixture) {
  const isLiked = liked.has(cardId)
  return {
    cardId,
    category,
    title,
    imageUrl,
    summary,
    verification,
    publishedAt,
    likeCount: likeCount + (isLiked ? 1 : 0),
    isLiked,
    isBookmarked: bookmarked.has(cardId),
  }
}

function toDetail(card: Fixture) {
  return {
    ...toCard(card),
    impacts: card.impacts,
    sources: card.sources,
    terms: fixtures.terms.filter((t) => card.termIds.includes(t.id)),
  }
}

/** 커서는 목록 안의 다음 위치를 그대로 쓴다 */
function page<T>(items: T[], cursor: string | null) {
  const start = Number(cursor ?? 0)
  const next = start + PAGE_SIZE
  return { items: items.slice(start, next), nextCursor: next < items.length ? String(next) : null, hasNext: next < items.length }
}

function send(res: ServerResponse, status: number, body?: unknown) {
  res.statusCode = status
  if (body === undefined) return res.end()
  res.setHeader('Content-Type', 'application/json')
  res.end(JSON.stringify(body))
}

async function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  let raw = ''
  for await (const chunk of req) raw += chunk
  return raw ? JSON.parse(raw) : {}
}

async function handle(req: IncomingMessage, res: ServerResponse, path: string, query: URLSearchParams) {
  const method = req.method ?? 'GET'
  const cardMatch = path.match(/^\/cards\/(\d+)(\/like|\/bookmark)?$/)

  if (method === 'POST' && path === '/auth/signup') return send(res, 201, { id: me.id })
  if (method === 'POST' && path === '/auth/login') {
    const { email } = await readJson(req)
    if (typeof email === 'string' && email) me = { ...me, email }
    return send(res, 200, { accessToken: 'mock-token', expiresIn: 60 * 60 * 24 })
  }
  if (path === '/users/me') {
    if (method === 'PATCH') {
      const body = await readJson(req)
      if (typeof body.nickname === 'string') me.nickname = body.nickname
      if (typeof body.userDomainCode === 'string') {
        const code = body.userDomainCode as keyof typeof DOMAIN_NAME
        me.userDomain = { ...me.userDomain, code, name: DOMAIN_NAME[code] }
      }
      if (Array.isArray(body.categoryPrefs)) me.categoryPrefs = body.categoryPrefs
    }
    return send(res, 200, me)
  }
  if (method === 'GET' && path === '/feed') {
    // 관심 분야 카드를 앞으로 당긴다. 실제 랭킹과는 다르고 화면 확인용이다
    const prefs = new Set(me.categoryPrefs.map((p) => p.categoryCode))
    const ordered = [...fixtures.cards].sort((a, b) => Number(prefs.has(b.category)) - Number(prefs.has(a.category)))
    return send(res, 200, page(ordered.map(toCard), query.get('cursor')))
  }
  if (method === 'GET' && path === '/me/bookmarks') {
    const items = fixtures.cards.filter((c) => bookmarked.has(c.cardId)).map(toCard)
    return send(res, 200, page(items, query.get('cursor')))
  }
  if (cardMatch) {
    const id = Number(cardMatch[1])
    const card = fixtures.cards.find((c) => c.cardId === id)
    if (!card) return send(res, 404, { error: { code: 'NOT_FOUND', message: '카드를 찾을 수 없습니다.' } })
    if (!cardMatch[2]) return send(res, 200, toDetail(card))
    const set = cardMatch[2] === '/like' ? liked : bookmarked
    if (method === 'POST') set.add(id)
    else set.delete(id)
    return send(res, 204)
  }
  if (method === 'GET' && path === '/terms') {
    const q = (query.get('q') ?? '').toLowerCase()
    const category = query.get('category')
    const items = fixtures.terms.filter(
      (t) => (!q || t.name.toLowerCase().includes(q)) && (!category || t.category === category),
    )
    return send(res, 200, page(items, query.get('cursor')))
  }
  if (method === 'POST' && path === '/interactions') return send(res, 201, { id: 1 })
  if (method === 'POST' && path === '/feedback') return send(res, 201, { id: 1 })

  send(res, 404, { error: { code: 'NOT_FOUND', message: `목업에 없는 API: ${method} ${path}` } })
}

export function mockApi(): Plugin {
  return {
    name: 'scrolit-mock-api',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use('/api/v1', (req, res) => {
        const url = new URL(req.url ?? '/', 'http://mock')
        handle(req, res, url.pathname, url.searchParams).catch((e: unknown) =>
          send(res, 500, { error: { code: 'MOCK_ERROR', message: String(e) } }),
        )
      })
    },
  }
}
