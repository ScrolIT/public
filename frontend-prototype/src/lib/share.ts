import { sendInteraction } from '@/api/activity'
import { summaryToPlainText } from '@/lib/summary'
import { useToastStore } from '@/stores/toastStore'
import type { Article } from '@/types'

export async function shareArticle(article: Article): Promise<void> {
  const text = `${article.title}\n\n${summaryToPlainText(article.summary)}`
  const url = `${window.location.origin}/feed/${article.id}`
  const data: ShareData = { title: article.title, text, url }

  if (navigator.share) {
    try {
      await navigator.share(data)
      sendInteraction({ newsCardId: article.id, type: 'share' })
    } catch {
      // 사용자가 공유 시트를 닫은 경우 등은 무시
    }
    return
  }

  try {
    await navigator.clipboard.writeText(`${text}\n\n${url}`)
    sendInteraction({ newsCardId: article.id, type: 'share' })
    useToastStore.getState().show('기사 내용을 클립보드에 복사했어요')
  } catch {
    useToastStore.getState().show('공유를 지원하지 않는 환경이에요')
  }
}
