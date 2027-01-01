import { useEffect, useState } from 'react'
import { measureWordmark } from '@/lib/wordmark'

export type WordmarkPhase =
  /** scroll — 소문자 l 두 개, 전부 밝게 */
  | 'plain'
  /** 앞의 scrol 이 가라앉음 */
  | 'dimmed'
  /** l→I, T 등장, 둘만 포인트 색 */
  | 'revealed'

interface Props {
  size: number
  phase: WordmarkPhase
  className?: string
}

/**
 * scrolIT 워드마크.
 *
 * l 과 I 를 같은 그리드 칸에 겹쳐두고 phase 에 따라 교체한다.
 * 40px 미만에서는 명조 세리프가 뭉개져 l 과 I 의 차이가 보이지 않으므로
 * 애니메이션 없이 revealed 고정으로만 쓴다 (상단바 로고 등).
 */
export function Wordmark({ size, phase, className = '' }: Props) {
  const [m, setM] = useState(() => measureWordmark())

  useEffect(() => {
    let alive = true
    void document.fonts?.ready.then(() => {
      if (alive) setM(measureWordmark())
    })
    return () => {
      alive = false
    }
  }, [])

  const revealed = phase === 'revealed'
  const dim = phase !== 'plain'

  return (
    <span
      className={`inline-flex items-baseline whitespace-nowrap font-wordmark font-semibold leading-none ${className}`}
      style={{ fontSize: size }}
      aria-label="scrolIT"
      role="img"
    >
      <span
        className="transition-colors duration-500"
        style={{ color: dim ? 'var(--color-ink-faint)' : 'var(--color-ink)' }}
      >
        scrol
      </span>

      <span className="inline-grid leading-none">
        <span
          className="col-start-1 row-start-1 justify-self-center transition-all duration-500"
          style={{
            transformOrigin: `50% ${m.baseline}`,
            opacity: revealed ? 0 : 1,
            transform: revealed ? `scaleY(${(1 / m.ratio).toFixed(4)})` : 'scaleY(1)',
            color: 'var(--color-ink)',
          }}
        >
          l
        </span>
        <span
          className="col-start-1 row-start-1 justify-self-center transition-all duration-500"
          style={{
            transformOrigin: `50% ${m.baseline}`,
            opacity: revealed ? 1 : 0,
            transform: revealed ? 'scaleY(1)' : `scaleY(${m.ratio.toFixed(4)})`,
            color: revealed ? 'var(--color-accent)' : 'var(--color-ink)',
          }}
        >
          I
        </span>
      </span>

      <span
        className="transition-all duration-500"
        style={{
          opacity: revealed ? 1 : 0,
          transform: revealed ? 'translateX(0)' : 'translateX(-0.12em)',
          color: revealed ? 'var(--color-accent)' : 'var(--color-ink)',
        }}
      >
        T
      </span>
    </span>
  )
}
