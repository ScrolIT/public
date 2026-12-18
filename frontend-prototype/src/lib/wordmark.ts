/**
 * 소문자 l 의 어센더는 대문자 높이보다 높다 (나눔명조 실측 8.2%).
 * 워드마크에서 l 을 I 로 바꿀 때 이 차이만큼 키가 튀므로,
 * 두 글자의 scaleY 를 서로 맞은편으로 움직여 중간에서 만나게 한다.
 * 비율은 하드코딩하지 않고 실제 로드된 폰트를 재서 쓴다.
 */
export interface WordmarkMetrics {
  /** l 어센더 / I 대문자높이 */
  ratio: number
  /** line-height:1 상자 안에서 베이스라인이 놓인 비율 (transform-origin 용) */
  baseline: string
}

const FALLBACK: WordmarkMetrics = { ratio: 1.082, baseline: '78%' }

export function measureWordmark(): WordmarkMetrics {
  if (typeof document === 'undefined') return FALLBACK
  const ctx = document.createElement('canvas').getContext('2d')
  if (!ctx) return FALLBACK

  const SIZE = 200
  ctx.font = `700 ${SIZE}px "Nanum Myeongjo", serif`
  const l = ctx.measureText('l')
  const i = ctx.measureText('I')
  if (!(l.actualBoundingBoxAscent > 0) || !(i.actualBoundingBoxAscent > 0)) return FALLBACK

  return {
    ratio: l.actualBoundingBoxAscent / i.actualBoundingBoxAscent,
    baseline: `${(((SIZE - l.actualBoundingBoxDescent) / SIZE) * 100).toFixed(1)}%`,
  }
}
