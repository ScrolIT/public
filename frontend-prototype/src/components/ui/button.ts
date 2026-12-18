/**
 * 화면 하단의 주 버튼. 흰 테두리의 알약 모양에 작은 글씨를 써서 가볍게 보이게 한다.
 * 배경은 거의 투명한 유리라 뒤 화면이 비친다.
 */
export const PRIMARY_BUTTON =
  'h-11 w-full rounded-full border border-ink/85 bg-white/[0.04] text-aux font-medium tracking-[0.04em] text-ink backdrop-blur-md transition active:scale-[0.99] active:bg-white/10 disabled:border-ink/25 disabled:text-ink-faint'

/** "다시 시도", "더 보기" 같은 작은 보조 버튼 */
export const GHOST_BUTTON =
  'rounded-full border border-ink/35 px-4 py-2 text-aux font-medium tracking-[0.02em] text-ink transition active:bg-white/10'

/** 카테고리·필터 칩. 선택되면 짙은 초록으로 채운다. 크기는 쓰는 쪽에서 padding 으로 정한다 */
export function chip(selected: boolean) {
  return `rounded-full border text-label font-normal tracking-[0.01em] transition-colors ${
    selected ? 'border-accent-deep bg-accent-deep text-white' : 'border-ink/25 text-ink-dim'
  }`
}
