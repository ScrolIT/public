import { useCallback, useEffect, useRef, useState } from 'react'
import { Wordmark, type WordmarkPhase } from '@/components/ui/Wordmark'
import { Newspaper } from './Newspaper'

/* ── 치수 ───────────────────────────────────────────────
   워드마크가 두루마리를 따라 올라와 화면 정중앙에 앉도록 역산했다.
   두루마리만 올라가면 워드마크가 중앙보다 한참 위에 서기 때문에,
   말리는 동안 신문 전체를 DRIFT 만큼 아래로 흘려보낸다. */
const PAPER_W = 190
const PAPER_H = 240
const MARK_SIZE = 48
const GAP = 30
const DIA_MIN = 5
const DIA_MAX = 22
/** 중앙에서 신문 시작점까지의 거리 */
const RISE = 170
const DRIFT = RISE - DIA_MAX / 2 - GAP - MARK_SIZE / 2

/* ── 타이밍(ms) ───────────────────────────────────────── */
const HOLD = 900 // 문구를 읽을 시간
const ROLL = 1350
const DIM = HOLD + ROLL + 200
const REVEAL = DIM + 600
const LEAVE = REVEAL + 1000
const DONE = LEAVE + 300

/** 모션을 줄인 환경에서도 신문은 보여준다 — 움직이지만 않을 뿐 */
const STILL_HOLD = 1100
const STILL_DONE = STILL_HOLD + 900

interface Props {
  onDone: () => void
}

export default function SplashScreen({ onDone }: Props) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const rafRef = useRef(0)
  const doneRef = useRef(false)
  const [progress, setProgress] = useState(0)
  const [phase, setPhase] = useState<WordmarkPhase>('plain')
  const [leaving, setLeaving] = useState(false)
  const [height, setHeight] = useState(0)

  const finish = useCallback(() => {
    if (doneRef.current) return
    doneRef.current = true
    onDone()
  }, [onDone])

  /** 탭하면 건너뛴다 — 매번 끝까지 보고 싶은 사람은 없다 */
  const skip = useCallback(() => {
    cancelAnimationFrame(rafRef.current)
    setLeaving(true)
    setTimeout(finish, 220)
  }, [finish])

  useEffect(() => {
    const el = hostRef.current
    if (!el) return
    setHeight(el.clientHeight)
    const ro = new ResizeObserver(() => setHeight(el.clientHeight))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const timers: number[] = []
    const at = (ms: number, fn: () => void) => timers.push(window.setTimeout(fn, ms))
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches

    if (reduce) {
      // 말리는 동작만 생략한다. 신문 자체를 건너뛰면 안 된다.
      at(STILL_HOLD, () => {
        setProgress(1)
        setPhase('revealed')
      })
      at(STILL_DONE, () => setLeaving(true))
      at(STILL_DONE + 300, finish)
    } else {
      at(HOLD, () => {
        const t0 = performance.now()
        const tick = (now: number) => {
          const t = Math.min((now - t0) / ROLL, 1)
          // 종이는 감길수록 빨리 감긴다 — 끝에서 가속
          const eased = t * t * (3 - 2 * t) * 0.3 + t * t * t * 0.7
          setProgress(Math.min(eased, 1))
          if (t < 1) rafRef.current = requestAnimationFrame(tick)
        }
        rafRef.current = requestAnimationFrame(tick)
      })
      at(DIM, () => setPhase('dimmed'))
      at(REVEAL, () => setPhase('revealed'))
      at(LEAVE, () => setLeaving(true))
      at(DONE, finish)
    }

    return () => {
      for (const t of timers) clearTimeout(t)
      cancelAnimationFrame(rafRef.current)
    }
  }, [finish])

  const p = progress
  const dia = DIA_MIN + (DIA_MAX - DIA_MIN) * p
  const centre = height / 2
  const zoneTop = centre - RISE + DRIFT * p
  const rollOffset = PAPER_H * (1 - p)
  const markTop = zoneTop + rollOffset + dia / 2 + GAP

  return (
    <div
      ref={hostRef}
      onClick={skip}
      className="absolute inset-0 z-50 cursor-pointer overflow-hidden bg-bg transition-opacity duration-300"
      style={{ opacity: leaving ? 0 : 1 }}
    >
      {height > 0 && (
        <div
          className="absolute left-1/2 will-change-transform"
          style={{ top: zoneTop, width: PAPER_W, height: PAPER_H, marginLeft: -PAPER_W / 2 }}
        >
          <div
            className="absolute inset-0"
            style={{ clipPath: `inset(0 0 ${(p * 100).toFixed(2)}% 0)` }}
          >
            <Newspaper />
          </div>

          {/* 두루마리가 아래 종이에 떨구는 그림자 */}
          <div
            className="absolute inset-x-0 h-6"
            style={{
              top: rollOffset + dia / 2,
              opacity: p > 0.005 && p < 0.99 ? 0.9 : 0,
              background: 'linear-gradient(180deg, rgba(0,0,0,.45), transparent)',
            }}
          />

          {/* 두루마리 — 감길수록 지름이 커진다 */}
          <div
            className="absolute rounded-full"
            style={{
              left: -5,
              right: -5,
              top: rollOffset - dia / 2,
              height: dia,
              opacity: p > 0.005 ? 1 : 0,
              background:
                'linear-gradient(180deg, rgba(0,0,0,.38) 0%, rgba(255,255,255,.12) 20%, #faf6f0 44%, #e4dcd0 72%, rgba(0,0,0,.34) 100%)',
              boxShadow: '0 7px 18px rgba(0,0,0,.75)',
            }}
          />
        </div>
      )}

      {height > 0 && (
        <div
          className="absolute inset-x-0 flex justify-center transition-opacity duration-500"
          style={{ top: markTop, opacity: p < 0.4 ? 0 : Math.min((p - 0.4) / 0.35, 1) }}
        >
          <Wordmark size={MARK_SIZE} phase={phase} />
        </div>
      )}
    </div>
  )
}
