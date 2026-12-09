import { BookOpen, Bookmark, Home, User } from 'lucide-react'
import { motion } from 'motion/react'
import { NavLink } from 'react-router'

const TABS = [
  { to: '/', label: '홈', Icon: Home },
  { to: '/glossary', label: '용어사전', Icon: BookOpen },
  { to: '/library', label: '보관함', Icon: Bookmark },
  { to: '/profile', label: 'MY', Icon: User },
]

export function TabBar() {
  return (
    <nav
      className="absolute inset-x-0 bottom-0 z-30 flex glass border-t pb-[max(6px,env(safe-area-inset-bottom))]"
      // glass 그대로면 뒤 목록 글씨가 탭 라벨과 겹쳐 읽힌다 — 배경만 더 불투명하게
      style={{ background: 'rgba(28, 28, 28, 0.92)' }}
    >
      {TABS.map(({ to, label, Icon }) => (
        <NavLink key={to} to={to} end={to === '/'} className="relative flex flex-1 flex-col items-center gap-1 py-2.5">
          {({ isActive }) => (
            <>
              {/* 각진 규칙에 맞춰 점이 아니라 상단 막대로 표시한다 */}
              {isActive && (
                <motion.span
                  layoutId="tab-indicator"
                  className="absolute inset-x-0 top-0 h-0.5 bg-accent"
                  transition={{ type: 'spring', stiffness: 500, damping: 40 }}
                />
              )}
              <Icon
                size={19}
                strokeWidth={isActive ? 2.2 : 1.9}
                className={isActive ? 'text-ink' : 'text-ink-faint'}
              />
              <span
                className={`text-meta font-semibold ${isActive ? 'text-ink' : 'text-ink-faint'}`}
              >
                {label}
              </span>
            </>
          )}
        </NavLink>
      ))}
    </nav>
  )
}
