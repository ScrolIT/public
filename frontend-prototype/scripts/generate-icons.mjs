// PWA 아이콘 PNG 생성 스크립트: npm run icons
import sharp from 'sharp'
import { mkdir } from 'node:fs/promises'

const BOLT = 'M552 96 328 512h144l-64 416 296-512H544l72-320z'

function iconSvg({ maskable = false } = {}) {
  // maskable은 세이프 존(중앙 80%)을 위해 심볼을 작게 배치한다
  const symbolScale = maskable ? 0.62 : 0.78
  const offset = (1024 * (1 - symbolScale)) / 2
  return `<?xml version="1.0" encoding="UTF-8"?>
<svg width="1024" height="1024" viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#101018"/>
      <stop offset="1" stop-color="#09090b"/>
    </linearGradient>
    <linearGradient id="bolt" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#7caaff"/>
      <stop offset="0.55" stop-color="#4d8dff"/>
      <stop offset="1" stop-color="#8b5cf6"/>
    </linearGradient>
  </defs>
  <rect width="1024" height="1024" rx="${maskable ? 0 : 224}" fill="url(#bg)"/>
  <circle cx="512" cy="512" r="430" fill="#4d8dff" opacity="0.08"/>
  <g transform="translate(${offset} ${offset}) scale(${symbolScale})">
    <path d="${BOLT}" fill="url(#bolt)"/>
  </g>
</svg>`
}

await mkdir('public', { recursive: true })

const jobs = [
  { file: 'public/pwa-192x192.png', size: 192, maskable: false },
  { file: 'public/pwa-512x512.png', size: 512, maskable: false },
  { file: 'public/pwa-maskable-512x512.png', size: 512, maskable: true },
  { file: 'public/apple-touch-icon.png', size: 180, maskable: true },
]

for (const { file, size, maskable } of jobs) {
  await sharp(Buffer.from(iconSvg({ maskable }))).resize(size, size).png().toFile(file)
  console.log('generated', file)
}
