import { Bookmark, Briefcase, Check, ChevronRight, Code2, GraduationCap, LogOut, Pencil } from 'lucide-react'
import { motion } from 'motion/react'
import { useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'
import { clearSession, updateMe } from '@/api/account'
import { errorMessage } from '@/api/client'
import { chip } from '@/components/ui/button'
import { Wordmark } from '@/components/ui/Wordmark'
import { useToastStore } from '@/stores/toastStore'
import { useUserStore } from '@/stores/userStore'
import { CATEGORY_LABEL, DOMAIN_LABEL, type Category, type UserDomain } from '@/types'

const DOMAIN_ICON: Record<UserDomain, ReactNode> = {
  developer: <Code2 size={21} strokeWidth={1.8} />,
  it_professional: <Briefcase size={21} strokeWidth={1.8} />,
  student: <GraduationCap size={21} strokeWidth={1.8} />,
}

const CATEGORIES = Object.keys(CATEGORY_LABEL) as Category[]

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-5">
      <h2 className="label mb-2.5 px-0.5 text-ink-dim">{title}</h2>
      {children}
    </section>
  )
}

function NicknameEditor({ nickname, onDone }: { nickname: string; onDone: () => void }) {
  const toast = useToastStore((s) => s.show)
  const [value, setValue] = useState(nickname)
  const [saving, setSaving] = useState(false)

  const save = async () => {
    const next = value.trim()
    if (!next || next === nickname) return onDone()
    setSaving(true)
    try {
      await updateMe({ nickname: next })
      onDone()
    } catch (e) {
      toast(errorMessage(e))
      setSaving(false)
    }
  }

  return (
    <form
      className="flex items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <input
        autoFocus
        value={value}
        maxLength={50}
        onChange={(e) => setValue(e.target.value)}
        className="h-9 min-w-0 flex-1 rounded-chip border border-accent bg-surface px-2.5 text-body font-semibold text-ink outline-none"
      />
      <button type="submit" disabled={saving} className="text-label font-semibold text-accent disabled:opacity-40">
        저장
      </button>
    </form>
  )
}

export default function ProfilePage() {
  const navigate = useNavigate()
  const nickname = useUserStore((s) => s.nickname)
  const email = useUserStore((s) => s.email)
  const domain = useUserStore((s) => s.domain)
  const interests = useUserStore((s) => s.interests)
  const toast = useToastStore((s) => s.show)
  const [editingName, setEditingName] = useState(false)
  const [saving, setSaving] = useState(false)

  const changeDomain = async (d: UserDomain) => {
    if (d === domain || saving) return
    setSaving(true)
    try {
      await updateMe({ domain: d })
      toast(`분석 프로필을 '${DOMAIN_LABEL[d]}'(으)로 바꿨어요`)
    } catch (e) {
      toast(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const toggleInterest = async (c: Category) => {
    if (saving) return
    const next = interests.includes(c) ? interests.filter((x) => x !== c) : [...interests, c]
    setSaving(true)
    try {
      await updateMe({ interests: next })
    } catch (e) {
      toast(errorMessage(e))
    } finally {
      setSaving(false)
    }
  }

  const logout = () => {
    clearSession()
    navigate('/login', { replace: true })
  }

  return (
    <div className="h-full overflow-y-auto overscroll-contain px-4 pb-[calc(76px+env(safe-area-inset-bottom))] pt-[max(20px,env(safe-area-inset-top))]">
      <h1 className="mb-5 text-card font-bold tracking-tight">MY</h1>

      <div className="mb-6 flex items-center gap-4">
        <div className="grid size-14 shrink-0 place-items-center rounded-card border border-accent text-accent">
          {DOMAIN_ICON[domain]}
        </div>
        <div className="min-w-0 flex-1">
          {editingName ? (
            <NicknameEditor nickname={nickname} onDone={() => setEditingName(false)} />
          ) : (
            <button
              type="button"
              onClick={() => setEditingName(true)}
              className="flex items-center gap-1.5 text-head font-bold"
            >
              <span className="truncate">{nickname || DOMAIN_LABEL[domain]}</span>
              <Pencil size={14} className="shrink-0 text-ink-dim" />
            </button>
          )}
          <p className="truncate text-label text-ink-dim">
            {DOMAIN_LABEL[domain]} · {email}
          </p>
        </div>
      </div>

      <Section title="분석 프로필">
        <div className="overflow-hidden rounded-card border border-line bg-surface">
          {(Object.keys(DOMAIN_LABEL) as UserDomain[]).map((d, i) => (
            <button
              key={d}
              type="button"
              disabled={saving}
              onClick={() => void changeDomain(d)}
              className={`flex w-full items-center gap-3.5 p-4 text-left ${
                i > 0 ? 'border-t border-line' : ''
              }`}
            >
              <span
                className={`grid size-10 shrink-0 place-items-center rounded-chip border ${
                  d === domain ? 'border-accent text-accent' : 'border-line text-ink-dim'
                }`}
              >
                {DOMAIN_ICON[d]}
              </span>
              <span
                className={`flex-1 text-body font-semibold ${d === domain ? 'text-ink' : 'text-ink-dim'}`}
              >
                {DOMAIN_LABEL[d]}
              </span>
              {d === domain && (
                <motion.span initial={{ scale: 0 }} animate={{ scale: 1 }} className="text-accent">
                  <Check size={16} strokeWidth={3} />
                </motion.span>
              )}
            </button>
          ))}
        </div>
        <p className="mt-2 px-0.5 text-label text-ink-faint">
          프로필에 맞춰 요약의 깊이와 영향 분석 관점이 달라져요.
        </p>
      </Section>

      <Section title="관심 분야">
        <div className="rounded-card border border-line bg-surface p-4">
          <div className="flex flex-wrap gap-2">
            {CATEGORIES.map((c) => {
              const selected = interests.includes(c)
              return (
                <button
                  key={c}
                  type="button"
                  disabled={saving}
                  onClick={() => void toggleInterest(c)}
                  className={`px-3 py-1.5 ${chip(selected)}`}
                >
                  {CATEGORY_LABEL[c]}
                </button>
              )
            })}
          </div>
          <p className="mt-3 text-label text-ink-dim">
            {interests.length === 0
              ? '아무것도 선택하지 않으면 전체 분야를 고르게 보여드려요.'
              : '선택한 분야를 앞쪽에 더 자주 보여드려요. 다른 분야도 조금씩 섞여요.'}
          </p>
        </div>
      </Section>

      <Section title="내 활동">
        <Link
          to="/library"
          className="flex items-center gap-3 rounded-card border border-line bg-surface p-4"
        >
          <Bookmark size={16} className="fill-ivory text-ivory" />
          <span className="flex-1 text-aux font-semibold text-ink">저장한 기사 보기</span>
          <ChevronRight size={16} className="text-ink-dim" />
        </Link>
      </Section>

      <Section title="앱">
        <div className="overflow-hidden rounded-card border border-line bg-surface">
          <button type="button" onClick={logout} className="flex w-full items-center gap-3 p-4 text-left">
            <LogOut size={17} className="text-ink-dim" />
            <span className="flex-1 text-body font-semibold">로그아웃</span>
            <ChevronRight size={16} className="text-ink-dim" />
          </button>
          <div className="flex items-center gap-3 border-t border-line p-4">
            <Wordmark size={15} phase="revealed" />
            <span className="flex-1 text-right text-aux text-ink-dim">0.3.0</span>
          </div>
        </div>
      </Section>
    </div>
  )
}
