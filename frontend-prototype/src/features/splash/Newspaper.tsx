/** 스플래시에서 말리는 신문. 문구는 한 줄을 넘기지 않는다. */
export const SPLASH_MESSAGE = '오늘의 테크 한 장'

const COLUMNS: number[][] = [
  [8, 1, 3],
  [5, 1, 6],
  [4, 1, 7],
]

export function Newspaper({ message = SPLASH_MESSAGE }: { message?: string }) {
  return (
    <div className="np absolute inset-0">
      <div className="np-inner">
        <div className="np-mh">테크일보</div>
        <div className="np-rule" />
        <div className="np-msg">{message}</div>
        <div className="np-cols">
          {COLUMNS.map((groups, ci) => (
            <div key={ci} className="np-col">
              {groups.flatMap((count, gi) =>
                Array.from({ length: count }, (_, li) => (
                  <span
                    key={`${gi}-${li}`}
                    className={`np-line ${gi === 1 ? 'np-line-short' : ''}`}
                  />
                )),
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
