import { motion } from 'motion/react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { login } from '@/api/account'
import { errorMessage } from '@/api/client'
import { PRIMARY_BUTTON } from '@/components/ui/button'
import { FIELD } from '@/components/ui/field'
import { Wordmark } from '@/components/ui/Wordmark'

export default function LoginPage() {
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async () => {
    if (!email.trim() || !password || submitting) return
    setSubmitting(true)
    setError(null)
    try {
      await login(email, password)
      navigate('/', { replace: true })
    } catch (e) {
      setError(errorMessage(e))
      setSubmitting(false)
    }
  }

  return (
    <div className="flex h-full flex-col bg-bg px-5 pb-[max(24px,env(safe-area-inset-bottom))] pt-[max(20px,env(safe-area-inset-top))]">
      <form
        className="flex flex-1 flex-col justify-center gap-2.5"
        onSubmit={(e) => {
          e.preventDefault()
          void submit()
        }}
      >
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="mb-8 flex flex-col items-center"
        >
          <Wordmark size={38} phase="revealed" />
          <p className="mt-2 text-aux font-medium text-ink-dim">다시 만나서 반가워요</p>
        </motion.div>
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
          placeholder="비밀번호"
          autoComplete="current-password"
          className={FIELD}
        />
        {error && <p className="px-1 text-aux font-semibold text-danger">{error}</p>}
        <button
          type="submit"
          disabled={!email.trim() || !password || submitting}
          className={`mt-2 ${PRIMARY_BUTTON}`}
        >
          {submitting ? '로그인하는 중…' : '로그인'}
        </button>
      </form>
      <Link to="/onboarding" className="py-2 text-center text-aux font-semibold text-ink-dim">
        처음이에요 · <span className="text-accent">가입하기</span>
      </Link>
    </div>
  )
}
