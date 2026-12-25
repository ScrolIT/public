/** 카테고리·도메인 코드는 백엔드 시드(V2__domain_tables.sql)와 같은 값을 쓴다 */
export type Category = 'ai' | 'dev' | 'tech' | 'hardware' | 'security' | 'policy' | 'biz'

export type UserDomain = 'developer' | 'it_professional' | 'student'

export type SourceType = 'github' | 'blog' | 'paper' | 'docs' | 'news'

/** 원문 기사 / 1차 소스 / 참고 자료 */
export type LinkType = 'original' | 'primary_source' | 'reference'

export type Verification = 'verified' | 'partial' | 'unverified'

export type InteractionType = 'view' | 'dislike' | 'skip' | 'share' | 'dwell'

export type DislikeReason = 'unclear' | 'not_understood' | 'not_interested' | 'not_helpful'

export interface Source {
  id: number
  linkType: LinkType
  sourceType: SourceType
  title: string
  publisher: string | null
  url: string
  /** 1차 소스로 확인한 사실. 원문 기사에는 없다 */
  verifiedFact: string | null
}

/** 피드·보관함 목록의 카드 한 장 */
export interface Article {
  id: number
  category: Category
  title: string
  imageUrl: string | null
  /** 3줄 요약. 사용자 도메인에 맞는 변종이 내려온다 */
  summary: string[]
  verification: Verification
  publishedAt: string
  likeCount: number
  isLiked: boolean
  isBookmarked: boolean
}

/** 카드 상세. 목록 필드에 영향·출처·용어가 더해진다 */
export interface ArticleDetail extends Article {
  impacts: Partial<Record<UserDomain, string>>
  sources: Source[]
  terms: Term[]
}

export interface Term {
  id: number
  name: string
  category: Category
  /** 일반 사용자 눈높이의 쉬운 해설 */
  definition: string
  /** 이해를 돕는 짧은 예시/비유 */
  example: string | null
}

export interface CursorPage<T> {
  items: T[]
  nextCursor: string | null
  hasNext: boolean
}

export interface CategoryPref {
  categoryCode: Category
  weight: number
}

export interface Me {
  id: number
  email: string
  nickname: string
  userDomain: { code: UserDomain; name: string; summaryDepth: string }
  categoryPrefs: CategoryPref[]
  createdAt: string
}

export const CATEGORY_LABEL: Record<Category, string> = {
  ai: 'AI',
  dev: '개발',
  tech: '테크',
  hardware: '하드웨어',
  security: '보안',
  policy: '정책',
  biz: '비즈니스',
}

export const DOMAIN_LABEL: Record<UserDomain, string> = {
  developer: '개발자',
  it_professional: '비개발 IT 직군',
  student: '학생·취준생',
}

export const DISLIKE_REASON_LABEL: Record<DislikeReason, string> = {
  unclear: '요약이 난해해요',
  not_understood: '읽어도 이해가 안 돼요',
  not_interested: '관심 없는 주제예요',
  not_helpful: '도움이 안 돼요',
}
