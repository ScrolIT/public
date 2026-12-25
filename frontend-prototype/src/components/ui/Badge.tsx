import { CATEGORY_LABEL, type Category } from '@/types'

/** 카테고리는 색이 아니라 밝은 회색 라벨로만 구분한다 */
export function CategoryBadge({ category }: { category: Category }) {
  return <span className="label text-ivory">{CATEGORY_LABEL[category] ?? category}</span>
}
