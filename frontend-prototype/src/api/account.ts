import { useAuthStore } from '@/stores/authStore'
import { useDetailStore } from '@/stores/detailStore'
import { useEngagementStore } from '@/stores/engagementStore'
import { useFeedStore } from '@/stores/feedStore'
import { INTEREST_WEIGHT, useUserStore } from '@/stores/userStore'
import type { Category, Me, UserDomain } from '@/types'
import { request } from './client'

export interface SignupInput {
  email: string
  password: string
  nickname: string
  userDomainCode: UserDomain
}

export async function login(email: string, password: string): Promise<void> {
  const res = await request<{ accessToken: string; expiresIn: number }>('/auth/login', {
    method: 'POST',
    body: { email: email.trim(), password },
  })
  useAuthStore.getState().setSession(res.accessToken, res.expiresIn)
  await loadMe()
}

/** 가입 후 바로 로그인하고, 온보딩에서 고른 관심 분야를 저장한다 */
export async function signup(input: SignupInput, interests: Category[]): Promise<void> {
  await request('/auth/signup', { method: 'POST', body: { ...input, email: input.email.trim() } })
  await login(input.email, input.password)
  if (interests.length > 0) await updateMe({ interests })
}

export async function loadMe(): Promise<void> {
  useUserStore.getState().applyMe(await request<Me>('/users/me'))
}

interface ProfilePatch {
  nickname?: string
  domain?: UserDomain
  interests?: Category[]
}

/**
 * 프로필을 바꾼다. 도메인은 요약 변종을, 관심 분야는 랭킹을 바꾸므로
 * 둘 중 하나라도 바뀌면 받아둔 피드를 버린다.
 */
export async function updateMe(patch: ProfilePatch): Promise<void> {
  const me = await request<Me>('/users/me', {
    method: 'PATCH',
    body: {
      nickname: patch.nickname,
      userDomainCode: patch.domain,
      categoryPrefs: patch.interests?.map((categoryCode) => ({ categoryCode, weight: INTEREST_WEIGHT })),
    },
  })
  useUserStore.getState().applyMe(me)
  if (patch.domain || patch.interests) {
    useFeedStore.getState().reset()
    useDetailStore.getState().reset()
  }
}

/** 로그아웃·토큰 만료 시 사용자별 상태를 모두 비운다 */
export function clearSession(): void {
  useAuthStore.getState().clear()
  useUserStore.getState().reset()
  useFeedStore.getState().reset()
  useDetailStore.getState().reset()
  useEngagementStore.getState().reset()
}
