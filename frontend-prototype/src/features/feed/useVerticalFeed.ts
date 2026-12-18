import { animate, useMotionValue } from 'motion/react'
import type { PanInfo } from 'motion/react'
import { useCallback, useEffect, useRef, useState } from 'react'

const SPRING = { type: 'spring' as const, stiffness: 320, damping: 36, restDelta: 0.5 }
/** 이 속도(px/s)를 넘긴 플릭은 이동량과 무관하게 페이지를 넘긴다 */
const FLICK_VELOCITY = 500
/** 화면 높이 대비 이 비율 이상 끌면 페이지를 넘긴다 */
const DISTANCE_RATIO = 0.22
/** 휠 델타를 이만큼 모으면 한 장 넘긴다 */
const WHEEL_THRESHOLD = 60
/**
 * 휠 이벤트가 이 시간(ms) 이상 끊겨야 다음 제스처로 본다.
 * 트랙패드·매직마우스는 손을 뗀 뒤에도 관성 휠 이벤트를 1~2초 보내므로
 * 고정 쿨다운을 쓰면 관성 꼬리가 한 장을 더 넘긴다.
 */
const WHEEL_GESTURE_GAP = 200

interface Options {
  count: number
  locked: boolean
  initialIndex?: number
  onIndexChange?: (index: number) => void
}

/**
 * Shorts/Reels 스타일 세로 스와이프 피드 제스처 훅.
 * 드래그 추적 → 속도/이동량 기반 스냅, 양 끝 러버밴드, 휠·키보드 지원.
 */
export function useVerticalFeed({ count, locked, initialIndex = 0, onIndexChange }: Options) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [index, setIndex] = useState(initialIndex)
  const indexRef = useRef(initialIndex)
  const y = useMotionValue(0)

  const panBase = useRef(0)
  const wheelAcc = useRef(0)
  /** 이번 휠 제스처에서 이미 한 장 넘겼는지 */
  const wheelConsumed = useRef(false)
  const lastWheelAt = useRef(0)

  const countRef = useRef(count)
  countRef.current = count
  const lockedRef = useRef(locked)
  lockedRef.current = locked

  /** 뷰포트(카드 1장) 높이 캐시 — 카드별 드래그 연동 연출에서도 참조한다 */
  const viewportRef = useRef(0)

  const height = useCallback(
    () => viewportRef.current || containerRef.current?.clientHeight || window.innerHeight,
    [],
  )

  const settle = useCallback(
    (target: number, velocity = 0) => {
      const clamped = Math.max(0, Math.min(countRef.current - 1, target))
      indexRef.current = clamped
      setIndex(clamped)
      onIndexChange?.(clamped)
      animate(y, -clamped * height(), { ...SPRING, velocity })
    },
    [y, height, onIndexChange],
  )

  // 컨테이너 크기 변화(회전, 주소창 등) 시 현재 카드 위치 유지.
  // ResizeObserver는 observe 직후 한 번 호출되므로 초기 위치 지정도 겸한다.
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      viewportRef.current = el.clientHeight
      y.set(-indexRef.current * height())
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [y, height])

  const rubber = useCallback((overshoot: number, h: number) => {
    const limit = h * 0.16
    return Math.sign(overshoot) * limit * (1 - 1 / (Math.abs(overshoot) / limit + 1))
  }, [])

  const onPanStart = useCallback(() => {
    if (lockedRef.current) return
    y.stop()
    panBase.current = y.get()
  }, [y])

  const onPan = useCallback(
    (_: PointerEvent, info: PanInfo) => {
      if (lockedRef.current) return
      const h = height()
      const min = -(countRef.current - 1) * h
      const raw = panBase.current + info.offset.y
      let next = raw
      if (raw > 0) next = rubber(raw, h)
      else if (raw < min) next = min + rubber(raw - min, h)
      y.set(next)
    },
    [y, height, rubber],
  )

  const onPanEnd = useCallback(
    (_: PointerEvent, info: PanInfo) => {
      if (lockedRef.current) return
      const h = height()
      const { offset, velocity } = info
      let target = indexRef.current
      if (Math.abs(velocity.y) > FLICK_VELOCITY) target += velocity.y < 0 ? 1 : -1
      else if (Math.abs(offset.y) > h * DISTANCE_RATIO) target += offset.y < 0 ? 1 : -1
      settle(target, velocity.y)
    },
    [height, settle],
  )

  const onWheel = useCallback(
    (e: React.WheelEvent) => {
      if (lockedRef.current) return
      const now = performance.now()
      // 이벤트가 잠시 끊겼으면 새 제스처다
      if (now - lastWheelAt.current > WHEEL_GESTURE_GAP) {
        wheelAcc.current = 0
        wheelConsumed.current = false
      }
      lastWheelAt.current = now
      // 한 제스처(관성 포함)에서는 한 장만 넘긴다
      if (wheelConsumed.current) return
      wheelAcc.current += e.deltaY
      if (Math.abs(wheelAcc.current) > WHEEL_THRESHOLD) {
        wheelConsumed.current = true
        settle(indexRef.current + (wheelAcc.current > 0 ? 1 : -1))
      }
    },
    [settle],
  )

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (lockedRef.current) return
      if (e.key === 'ArrowDown' || e.key === 'PageDown') settle(indexRef.current + 1)
      else if (e.key === 'ArrowUp' || e.key === 'PageUp') settle(indexRef.current - 1)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [settle])

  return { containerRef, y, index, viewportRef, onPanStart, onPan, onPanEnd, onWheel }
}
