import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface AuthState {
  token: string | null
  /** 토큰 만료 시각 (epoch ms) */
  expiresAt: number
  setSession: (token: string, expiresInSec: number) => void
  clear: () => void
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      expiresAt: 0,
      setSession: (token, expiresInSec) => set({ token, expiresAt: Date.now() + expiresInSec * 1000 }),
      clear: () => set({ token: null, expiresAt: 0 }),
    }),
    { name: 'scrolit-auth' },
  ),
)

/** 만료된 토큰은 없는 것으로 본다 */
export function selectIsAuthenticated(s: AuthState): boolean {
  return s.token !== null && s.expiresAt > Date.now()
}
