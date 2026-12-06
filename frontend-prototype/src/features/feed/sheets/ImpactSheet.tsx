import { Zap } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useState } from 'react'
import { BottomSheet } from '@/components/ui/BottomSheet'
import { chip } from '@/components/ui/button'
import { useUserStore } from '@/stores/userStore'
import { DOMAIN_LABEL, type UserDomain } from '@/types'
import { DetailPlaceholder, type DetailState } from './DetailPlaceholder'

const DOMAINS: UserDomain[] = ['developer', 'it_professional', 'student']

export function ImpactSheet({
  open,
  detail: state,
  onClose,
}: {
  open: boolean
  detail: DetailState
  onClose: () => void
}) {
  const myDomain = useUserStore((s) => s.domain)
  const [viewDomain, setViewDomain] = useState<UserDomain>(myDomain)

  // 열릴 때마다 내 프로필 기준으로 초기화
  useEffect(() => {
    if (open) setViewDomain(myDomain)
  }, [open, myDomain])

  const impact = state.detail?.impacts[viewDomain]

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="내게 미치는 영향"
      icon={<Zap size={18} className="text-accent" />}
    >
      <p className="mb-3 text-aux font-medium text-ink-faint">
        프로필 정보 기반 분석 · <span className="font-semibold text-ink-dim">{DOMAIN_LABEL[myDomain]}</span>
      </p>

      <div className="mb-4 flex gap-1.5">
        {DOMAINS.map((d) => {
          const selected = d === viewDomain
          return (
            <button
              key={d}
              type="button"
              onClick={() => setViewDomain(d)}
              className={`px-3 py-1.5 ${chip(selected)}`}
            >
              {DOMAIN_LABEL[d]}
              {d === myDomain && ' ·나'}
            </button>
          )
        })}
      </div>

      {state.detail ? (
        <div className="rounded-card border border-line bg-surface-2 p-4">
          <AnimatePresence mode="wait">
            <motion.p
              key={viewDomain}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -8 }}
              transition={{ duration: 0.18 }}
              className={`text-body leading-[1.7] ${impact ? 'text-ink/85' : 'text-ink-faint'}`}
            >
              {impact ?? '이 기사는 아직 이 직군 관점의 분석이 없어요.'}
            </motion.p>
          </AnimatePresence>
        </div>
      ) : (
        <DetailPlaceholder state={state} />
      )}

      <p className="mt-4 text-label leading-relaxed text-ink-faint">
        MY 탭에서 기본 프로필을 바꾸면 모든 기사의 분석 관점이 함께 바뀌어요.
      </p>
    </BottomSheet>
  )
}
