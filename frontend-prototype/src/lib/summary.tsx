import type { ReactNode } from 'react'
import type { Term } from '@/types'

interface Match {
  start: number
  end: number
  termId: number
}

/** "LLM (대규모 언어 모델)" 처럼 괄호 설명이 붙은 용어는 앞부분만으로도 찾는다 */
function aliases(name: string): string[] {
  const base = name.replace(/\s*\(.*\)\s*$/, '').trim()
  return [name, base].filter((a, i, all) => a.length >= 2 && all.indexOf(a) === i)
}

function findTerms(line: string, terms: Term[]): Match[] {
  const lower = line.toLowerCase()
  const found: Match[] = []
  for (const term of terms) {
    for (const alias of aliases(term.name)) {
      const start = lower.indexOf(alias.toLowerCase())
      if (start >= 0) {
        found.push({ start, end: start + alias.length, termId: term.id })
        break
      }
    }
  }
  // 앞에서부터, 겹치면 먼저 나온 것을 남긴다
  found.sort((a, b) => a.start - b.start || b.end - a.end)
  const kept: Match[] = []
  for (const m of found) {
    if (kept.length === 0 || m.start >= kept[kept.length - 1].end) kept.push(m)
  }
  return kept
}

/**
 * 요약문에서 카드 상세의 용어가 나오는 곳을 탭 가능한 하이라이트로 렌더링한다.
 * 화면에서 포인트 색(민트)은 "누를 수 있는 것"을 뜻하므로 용어도 같은 색을 쓴다.
 * 백엔드는 요약에 용어 마커를 심지 않으므로(api-spec F3) 용어 이름으로 찾는다.
 */
export function renderSummaryLine(line: string, terms: Term[], onTermTap?: (termId: number) => void): ReactNode[] {
  const nodes: ReactNode[] = []
  let lastIndex = 0
  for (const m of findTerms(line, terms)) {
    if (m.start > lastIndex) nodes.push(line.slice(lastIndex, m.start))
    nodes.push(
      <button
        key={m.start}
        type="button"
        onClick={(e) => {
          e.stopPropagation()
          onTermTap?.(m.termId)
        }}
        className="inline cursor-pointer border-none bg-transparent p-0 text-left font-semibold text-accent underline decoration-accent/50 decoration-dotted decoration-2 underline-offset-4 active:opacity-70"
      >
        {line.slice(m.start, m.end)}
      </button>,
    )
    lastIndex = m.end
  }
  if (lastIndex < line.length) nodes.push(line.slice(lastIndex))
  return nodes
}

/** 공유·미리보기용 순수 텍스트 */
export function summaryToPlainText(summary: string[]): string {
  return summary.join('\n')
}
