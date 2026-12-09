import { useArticleDetail } from '@/stores/detailStore'
import type { Article } from '@/types'
import { FeedbackSheet } from './FeedbackSheet'
import { GlossarySheet } from './GlossarySheet'
import { ImpactSheet } from './ImpactSheet'

export type SheetKind = 'impact' | 'glossary' | 'feedback'

export interface SheetState {
  kind: SheetKind
  termId?: number
}

/** 기사 하나에 딸린 바텀시트들을 한 번에 렌더링한다 (피드/보관함 뷰어 공용) */
export function ArticleSheets({
  article,
  sheet,
  onClose,
}: {
  article: Article | undefined
  sheet: SheetState | null
  onClose: () => void
}) {
  // 영향·용어는 카드 상세(GET /cards/{id})에만 있다
  const detail = useArticleDetail(article?.id)
  if (!article) return null
  return (
    <>
      <ImpactSheet open={sheet?.kind === 'impact'} detail={detail} onClose={onClose} />
      <GlossarySheet
        open={sheet?.kind === 'glossary'}
        detail={detail}
        focusTermId={sheet?.termId}
        onClose={onClose}
      />
      <FeedbackSheet open={sheet?.kind === 'feedback'} article={article} onClose={onClose} />
    </>
  )
}
