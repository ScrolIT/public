import { useCallback, useEffect, useState } from 'react'
import { BrowserRouter, Navigate, Outlet, Route, Routes } from 'react-router'
import { clearSession, loadMe } from '@/api/account'
import { setUnauthorizedHandler } from '@/api/client'
import { TabBar } from '@/components/ui/TabBar'
import { ToastHost } from '@/components/ui/ToastHost'
import LoginPage from '@/features/auth/LoginPage'
import FeedPage from '@/features/feed/FeedPage'
import GlossaryPage from '@/features/glossary/GlossaryPage'
import HomePage from '@/features/home/HomePage'
import LibraryPage from '@/features/library/LibraryPage'
import OnboardingPage from '@/features/onboarding/OnboardingPage'
import ProfilePage from '@/features/profile/ProfilePage'
import SplashScreen from '@/features/splash/SplashScreen'
import { selectIsAuthenticated, useAuthStore } from '@/stores/authStore'

// 토큰이 만료되거나 서버가 거부하면 세션을 비운다. 아래 가드가 로그인 화면으로 보낸다
setUnauthorizedHandler(clearSession)

/** 로그인한 사용자만 통과시킨다. 계정이 없으면 온보딩(가입)부터 */
function RequireAuth({ children }: { children: React.ReactNode }) {
  const authed = useAuthStore(selectIsAuthenticated)
  if (!authed) return <Navigate to="/onboarding" replace />
  return <>{children}</>
}

/** 이미 로그인했다면 온보딩·로그인 화면을 건너뛴다 */
function GuestOnly({ children }: { children: React.ReactNode }) {
  const authed = useAuthStore(selectIsAuthenticated)
  if (authed) return <Navigate to="/" replace />
  return <>{children}</>
}

/** 탭바가 붙는 화면들 */
function TabShell() {
  return (
    <RequireAuth>
      <div className="relative h-full">
        <main className="h-full">
          <Outlet />
        </main>
        <TabBar />
      </div>
    </RequireAuth>
  )
}

export default function App() {
  const [splashDone, setSplashDone] = useState(false)
  const finishSplash = useCallback(() => setSplashDone(true), [])

  // 저장된 토큰으로 시작하면 프로필(도메인·관심 분야)을 서버 값으로 맞춘다
  useEffect(() => {
    if (selectIsAuthenticated(useAuthStore.getState())) void loadMe().catch(() => {})
  }, [])

  return (
    <div className="flex h-dvh w-full items-center justify-center bg-bg">
      {/* 모바일: 풀스크린 / 데스크톱: 중앙 폰 프레임 */}
      <div className="relative h-dvh w-full overflow-hidden bg-bg md:h-[min(932px,94dvh)] md:w-[430px] md:rounded-[1.25rem] md:ring-1 md:ring-line">
        <BrowserRouter>
          <Routes>
            <Route
              path="/onboarding"
              element={
                <GuestOnly>
                  <OnboardingPage />
                </GuestOnly>
              }
            />
            <Route
              path="/login"
              element={
                <GuestOnly>
                  <LoginPage />
                </GuestOnly>
              }
            />
            <Route
              path="/feed/:articleId"
              element={
                <RequireAuth>
                  <FeedPage />
                </RequireAuth>
              }
            />
            <Route element={<TabShell />}>
              <Route path="/" element={<HomePage />} />
              <Route path="/glossary" element={<GlossaryPage />} />
              <Route path="/library" element={<LibraryPage />} />
              <Route path="/profile" element={<ProfilePage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>

        {!splashDone && (
          <SplashScreen onDone={finishSplash} />
        )}
        <ToastHost />
      </div>
    </div>
  )
}
