import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import type { Category, Me, UserDomain } from '@/types'

/** 관심 분야로 고른 카테고리에 주는 가중치. 고르지 않은 카테고리는 서버 기본값 1.0 이다 */
export const INTEREST_WEIGHT = 1.5

interface UserState {
  nickname: string
  email: string
  domain: UserDomain
  interests: Category[]
  /** GET/PATCH /users/me 응답을 그대로 반영한다 */
  applyMe: (me: Me) => void
  reset: () => void
}

const INITIAL = { nickname: '', email: '', domain: 'student' as UserDomain, interests: [] as Category[] }

export const useUserStore = create<UserState>()(
  persist(
    (set) => ({
      ...INITIAL,
      applyMe: (me) =>
        set({
          nickname: me.nickname,
          email: me.email,
          domain: me.userDomain.code,
          interests: me.categoryPrefs.filter((p) => p.weight > 1).map((p) => p.categoryCode),
        }),
      reset: () => set(INITIAL),
    }),
    // v0: 목업 시절 로컬 전용 프로필(코드값 형식이 다르다). 버전을 올려 버리고 서버 값으로 다시 채운다
    { name: 'scrolit-user', version: 1, migrate: () => INITIAL },
  ),
)
