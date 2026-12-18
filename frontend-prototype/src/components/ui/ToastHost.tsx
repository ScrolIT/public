import { AnimatePresence, motion } from 'motion/react'
import { useToastStore } from '@/stores/toastStore'

export function ToastHost() {
  const toasts = useToastStore((s) => s.toasts)

  return (
    <div className="pointer-events-none absolute inset-x-0 top-[max(16px,env(safe-area-inset-top))] z-[70] flex flex-col items-center gap-2 px-6">
      <AnimatePresence>
        {toasts.map((toast) => (
          <motion.div
            key={toast.id}
            initial={{ opacity: 0, y: -14 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10 }}
            transition={{ type: 'spring', stiffness: 500, damping: 34 }}
            className="glass rounded-full border px-4 py-2.5 text-aux font-semibold text-ink"
          >
            {toast.message}
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  )
}
