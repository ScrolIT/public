import { Heart } from 'lucide-react'
import { motion } from 'motion/react'

export interface Burst {
  id: number
  x: number
  y: number
  rotate: number
}

/** 더블탭 지점에서 터지는 하트 — 좋아요는 액센트 색을 쓴다 */
export function HeartBurst({ burst, onDone }: { burst: Burst; onDone: (id: number) => void }) {
  return (
    <motion.div
      className="pointer-events-none absolute z-30"
      style={{ left: burst.x, top: burst.y, x: '-50%', y: '-50%' }}
      initial={{ scale: 0, opacity: 0, rotate: burst.rotate }}
      animate={{ scale: [0, 1.25, 1], opacity: [0, 1, 1, 0], y: ['-50%', '-50%', '-180%'] }}
      transition={{ duration: 0.9, times: [0, 0.25, 0.6, 1], ease: 'easeOut' }}
      onAnimationComplete={() => onDone(burst.id)}
    >
      <Heart
        size={84}
        className="fill-accent text-accent drop-shadow-[0_4px_24px_rgba(111,227,160,0.5)]"
      />
    </motion.div>
  )
}
