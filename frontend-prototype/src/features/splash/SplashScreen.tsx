import { useCallback, useEffect, useRef, useState } from 'react'
import { Wordmark, type WordmarkPhase } from '@/components/ui/Wordmark'

const MARK_SIZE = 48

/* ── 타이밍(ms) ───────────────────────────────────────── */
const DIM = 700 // scroll 을 읽을 시간
const REVEAL = DIM + 600
const LEAVE = REVEAL + 1000
const DONE = LEAVE + 300

/** 모션을 줄인 환경에서는 바뀐 워드마크만 잠깐 보여준다 */
const STILL_DONE = 1200

interface Props {
  onDone: () => void
}

export default function SplashScreen({ onDone }: Props) {
  const doneRef = useRef(false)
  const [phase, setPhase] = useState<WordmarkPhase>('plain')
  const [leaving, setLeaving] = useState(false)

  const finish = useCallback(() => {
    if (doneRef.current) return
    doneRef.current = true
    onDone()
  }, [onDone])

  /** 탭하면 건너뛴다 — 매번 끝까지 보고 싶은 사람은 없다 */
  const skip = useCallback(() => {
    setLeaving(true)
    setTimeout(finish, 220)
  }, [finish])

  useEffect(() => {
    const timers: number[] = []
    const at = (ms: number, fn: () => void) => timers.push(window.setTimeout(fn, ms))
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches

    if (reduce) {
      setPhase('revealed')
      at(STILL_DONE, () => setLeaving(true))
      at(STILL_DONE + 300, finish)
    } else {
      at(DIM, () => setPhase('dimmed'))
      at(REVEAL, () => setPhase('revealed'))
      at(LEAVE, () => setLeaving(true))
      at(DONE, finish)
    }

    return () => {
      for (const t of timers) clearTimeout(t)
    }
  }, [finish])

  return (
    <div
      onClick={skip}
      className="absolute inset-0 z-50 flex cursor-pointer items-center justify-center bg-bg transition-opacity duration-300"
      style={{ opacity: leaving ? 0 : 1 }}
    >
      <Wordmark size={MARK_SIZE} phase={phase} />
    </div>
  )
}
