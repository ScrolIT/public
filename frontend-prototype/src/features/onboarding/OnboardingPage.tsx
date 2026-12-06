import { ArrowLeft, BookOpen, Briefcase, Check, Code2, GraduationCap, Newspaper } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'
import { signup } from '@/api/account'
import { errorMessage } from '@/api/client'
import { chip, PRIMARY_BUTTON } from '@/components/ui/button'
import { FIELD } from '@/components/ui/field'
import { Wordmark } from '@/components/ui/Wordmark'
import { CATEGORY_LABEL, DOMAIN_LABEL, type Category, type UserDomain } from '@/types'

const FEATURES = [
  {
    icon: <BookOpen size={19} strokeWidth={1.8} className="text-accent" />,
    title: '쉬운 용어 사전',
    desc: '어려운 IT 용어, 탭 한 번이면 쉬운 말로.',
  },
  {
    icon: <Briefcase size={19} strokeWidth={1.8} className="text-accent" />,
    title: '내게 미치는 영향',
    desc: '같은 뉴스도 내 직군 관점으로 분석해요.',
  },
  {
    icon: <Newspaper size={19} strokeWidth={1.8} className="text-accent" />,
    title: '오늘의 테크 한 장',
    desc: '세 줄 요약으로 스와이프하며 읽어요.',
  },
]

const DOMAIN_OPTIONS: { value: UserDomain; icon: ReactNode; desc: string }[] = [
  { value: 'developer', icon: <Code2 size={21} strokeWidth={1.8} />, desc: '기술 스택·아키텍처 관점의 깊이 있는 분석' },
  { value: 'it_professional', icon: <Briefcase size={21} strokeWidth={1.8} />, desc: '기획·비즈니스 관점의 실무 영향 분석' },
  { value: 'student', icon: <GraduationCap size={21} strokeWidth={1.8} />, desc: '기초 개념 설명과 커리어 관점 분석' },
]

const CATEGORIES = Object.keys(CATEGORY_LABEL) as Category[]

const stepVariants = {
  enter: { opacity: 0, x: 50 },
  center: { opacity: 1, x: 0 },
  exit: { opacity: 0, x: -50 },
}


export default function OnboardingPage() {
  const navigate = useNavigate()
  const [step, setStep] = useState(0)
  const [domain, setDomain] = useState<UserDomain | null>(null)
  const [interests, setInterests] = useState<Category[]>([])
  const [nickname, setNickname] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const accountValid = nickname.trim().length > 0 && /\S+@\S+\.\S+/.test(email.trim()) && password.length >= 8

  // 고른 프로필로 가입하고, 바로 로그인해 관심 분야까지 저장한다
  const finish = async () => {
    if (!domain || !accountValid || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      await signup({ email, password, nickname: nickname.trim(), userDomainCode: domain }, interests)
      navigate('/', { replace: true })
    } catch (e) {
      setError(errorMessage(e))
      setSubmitting(false)
    }
  }

  const toggleInterest = (c: Category) =>
    setInterests((prev) => (prev.includes(c) ? prev.filter((x) => x !== c) : [...prev, c]))

  return (
    <div className="relative flex h-full flex-col overflow-hidden bg-bg px-5 pb-[max(24px,env(safe-area-inset-bottom))] pt-[max(20px,env(safe-area-inset-top))]">
      <div className="mb-2 flex h-10 items-center justify-between">
        <button
          type="button"
          onClick={() => setStep((s) => Math.max(0, s - 1))}
          className={`grid size-9 place-items-center rounded-chip border border-line text-ink-dim active:scale-90 ${
            step === 0 ? 'pointer-events-none opacity-0' : ''
          }`}
          aria-label="이전 단계"
        >
          <ArrowLeft size={17} />
        </button>
        <div className="flex gap-1.5">
          {[0, 1, 2, 3].map((i) => (
            <motion.span
              key={i}
              animate={{ width: i === step ? 18 : 6, opacity: i <= step ? 1 : 0.3 }}
              className="h-0.5 bg-accent"
            />
          ))}
        </div>
        <span className="w-9" />
      </div>

      <AnimatePresence mode="wait">
        {step === 0 && (
          <motion.div
            key="intro"
            variants={stepVariants}
            initial="enter"
            animate="center"
            exit="exit"
            transition={{ duration: 0.25 }}
            className="flex min-h-0 flex-1 flex-col"
          >
            <div className="flex flex-1 flex-col items-center justify-center">
              <motion.div
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 0.1 }}
                className="mb-2"
              >
                <Wordmark size={42} phase="revealed" />
              </motion.div>
              <p className="mb-8 mt-1.5 text-aux font-medium text-ink-dim">
                오늘의 테크 한 장
              </p>
              <div className="flex w-full flex-col gap-2.5">
                {FEATURES.map((f, i) => (
                  <motion.div
                    key={f.title}
                    initial={{ opacity: 0, y: 14 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: 0.25 + i * 0.1 }}
                    className="flex items-center gap-3.5 rounded-card border border-line bg-surface p-4"
                  >
                    <span className="grid size-10 shrink-0 place-items-center rounded-chip border border-line">
                      {f.icon}
                    </span>
                    <div>
                      <p className="text-body font-semibold">{f.title}</p>
                      <p className="text-aux text-ink-dim">{f.desc}</p>
                    </div>
                  </motion.div>
                ))}
              </div>
            </div>
            <button type="button" onClick={() => setStep(1)} className={PRIMARY_BUTTON}>
              시작하기
            </button>
            <Link to="/login" className="mt-3 py-2 text-center text-aux font-semibold text-ink-dim">
              이미 계정이 있어요 · <span className="text-accent">로그인</span>
            </Link>
          </motion.div>
        )}

        {step === 1 && (
          <motion.div
            key="domain"
            variants={stepVariants}
            initial="enter"
            animate="center"
            exit="exit"
            transition={{ duration: 0.25 }}
            className="flex min-h-0 flex-1 flex-col"
          >
            <h1 className="mt-4 text-card font-bold leading-snug tracking-tight">
              어떤 분이신가요?
            </h1>
            <p className="mb-6 mt-1.5 text-aux text-ink-dim">
              뉴스의 영향 분석 관점이 프로필에 맞춰 달라져요.
            </p>
            <div className="flex flex-1 flex-col gap-2.5">
              {DOMAIN_OPTIONS.map((opt) => {
                const selected = domain === opt.value
                return (
                  <motion.button
                    key={opt.value}
                    type="button"
                    whileTap={{ scale: 0.98 }}
                    onClick={() => setDomain(opt.value)}
                    className={`flex items-center gap-4 rounded-card border p-4 text-left transition-colors ${
                      selected ? 'border-accent bg-accent/8' : 'border-line bg-surface'
                    }`}
                  >
                    <span
                      className={`grid size-11 shrink-0 place-items-center rounded-chip border ${
                        selected ? 'border-accent text-accent' : 'border-line text-ink-dim'
                      }`}
                    >
                      {opt.icon}
                    </span>
                    <div className="flex-1">
                      <p className="text-body font-semibold">{DOMAIN_LABEL[opt.value]}</p>
                      <p className="mt-0.5 text-aux leading-snug text-ink-dim">{opt.desc}</p>
                    </div>
                    {selected && (
                      <motion.span initial={{ scale: 0 }} animate={{ scale: 1 }} className="text-accent">
                        <Check size={16} strokeWidth={3} />
                      </motion.span>
                    )}
                  </motion.button>
                )
              })}
            </div>
            <button type="button" disabled={!domain} onClick={() => setStep(2)} className={PRIMARY_BUTTON}>
              다음
            </button>
          </motion.div>
        )}

        {step === 2 && (
          <motion.div
            key="interests"
            variants={stepVariants}
            initial="enter"
            animate="center"
            exit="exit"
            transition={{ duration: 0.25 }}
            className="flex min-h-0 flex-1 flex-col"
          >
            <h1 className="mt-4 text-card font-bold leading-snug tracking-tight">
              관심 분야를 골라주세요
            </h1>
            <p className="mb-6 mt-1.5 text-aux text-ink-dim">
              선택한 분야 위주로 피드를 채워드려요. 건너뛰면 전체를 보여드려요.
            </p>
            <div className="flex flex-1 flex-wrap content-start gap-2">
              {CATEGORIES.map((c) => {
                const selected = interests.includes(c)
                return (
                  <motion.button
                    key={c}
                    type="button"
                    whileTap={{ scale: 0.95 }}
                    onClick={() => toggleInterest(c)}
                    className={`px-3.5 py-2 ${chip(selected)}`}
                  >
                    {CATEGORY_LABEL[c]}
                  </motion.button>
                )
              })}
            </div>
            <button type="button" onClick={() => setStep(3)} className={PRIMARY_BUTTON}>
              {interests.length > 0 ? `${interests.length}개 분야 선택 · 다음` : '전체 분야로 · 다음'}
            </button>
          </motion.div>
        )}

        {step === 3 && (
          <motion.form
            key="account"
            variants={stepVariants}
            initial="enter"
            animate="center"
            exit="exit"
            transition={{ duration: 0.25 }}
            className="flex min-h-0 flex-1 flex-col"
            onSubmit={(e) => {
              e.preventDefault()
              void finish()
            }}
          >
            <h1 className="mt-4 text-card font-bold leading-snug tracking-tight">
              마지막으로 계정을 만들어요
            </h1>
            <p className="mb-6 mt-1.5 text-aux text-ink-dim">
              저장한 기사와 맞춤 피드를 어느 기기에서든 이어볼 수 있어요.
            </p>
            <div className="flex flex-1 flex-col gap-2.5">
              <input
                value={nickname}
                onChange={(e) => setNickname(e.target.value)}
                maxLength={50}
                placeholder="닉네임"
                autoComplete="nickname"
                className={FIELD}
              />
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="이메일"
                autoComplete="email"
                className={FIELD}
              />
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                maxLength={72}
                placeholder="비밀번호 (8자 이상)"
                autoComplete="new-password"
                className={FIELD}
              />
              {error && <p className="px-1 text-aux font-semibold text-danger">{error}</p>}
            </div>
            <button type="submit" disabled={!accountValid || submitting} className={PRIMARY_BUTTON}>
              {submitting ? '가입하는 중…' : '가입하고 시작하기'}
            </button>
          </motion.form>
        )}
      </AnimatePresence>
    </div>
  )
}
