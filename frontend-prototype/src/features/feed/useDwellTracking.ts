import { useEffect, useRef } from 'react'
import { sendInteraction } from '@/api/activity'

/** 이 시간 안에 넘기면 "건너뜀"으로 본다 (조사·설계 문서의 "3초 안에 넘김") */
const SKIP_MS = 3000

/**
 * 지금 보고 있는 카드의 노출·체류 시간을 기록한다.
 * - 카드가 화면에 서면 view
 * - 카드를 떠나면 체류 시간과 함께 dwell(3초 이상) 또는 skip(3초 미만)
 * 앱을 백그라운드로 보내면 그 시점까지를 한 번 끊어서 보낸다.
 */
export function useDwellTracking(articleId: number | undefined) {
  const session = useRef<{ id: number; since: number } | null>(null)

  useEffect(() => {
    if (articleId === undefined) return

    const start = () => {
      session.current = { id: articleId, since: performance.now() }
    }
    const flush = () => {
      const s = session.current
      if (!s) return
      session.current = null
      const dwellMs = Math.round(performance.now() - s.since)
      sendInteraction({ newsCardId: s.id, type: dwellMs < SKIP_MS ? 'skip' : 'dwell', dwellMs })
    }
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') flush()
      else start()
    }

    sendInteraction({ newsCardId: articleId, type: 'view' })
    start()
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('pagehide', flush)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('pagehide', flush)
      flush()
    }
  }, [articleId])
}
