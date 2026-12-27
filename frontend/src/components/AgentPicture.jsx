// 특화 에이전트의 얼굴 - 사람이 올린 사진이거나 봇 얼굴이다(D769). 봇은 머리의 그림 위에 얼굴을 얹고(lib/agentFaces.js), 판이나 테 없이 바탕에 바로 선다.
import { useState } from 'react'
import { FACES, eyeFit, eyeSeat, shownFace } from '../lib/agentFaces.js'

const HEADS = import.meta.glob('../assets/agent-heads/*.webp', { eager: true, query: '?url', import: 'default' })

export default function AgentPicture({ picture, size, className = 'agent-face', label = null }) {
  const [lost, setLost] = useState('')
  if (picture.image && picture.image !== lost) {
    return (
      <img src={picture.image} alt={label || ''} width={size} height={size} draggable={false} onError={() => setLost(picture.image)}
        className={`agent-photo aspect-square shrink-0 rounded-full object-cover ${className}`} />
    )
  }
  const { icon, color, head } = shownFace(picture)
  const { weight, line, fill } = FACES.get(icon).eyes
  const [bold, larger] = eyeFit(size)
  const { at: [x, y], zoom } = eyeSeat({ icon, head }, larger)
  return (
    <span className={`bot-face ${className}`} style={{ width: size, height: size }} data-face={`${icon} ${color}`} data-head={head} data-glow={size >= 36 ? '' : undefined}
      {...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' })}>
      <img src={HEADS[`../assets/agent-heads/${head}-${color}.webp`]} alt="" draggable={false} decoding="sync" />
      <svg viewBox="0 0 100 100">
        <g transform={`translate(${x} ${y}) scale(${zoom}) translate(-50 -50)`}>
          {line && <path d={line} fill="none" strokeWidth={weight * bold} />}
          {fill && <path d={fill} strokeWidth={(bold - 1) * 6} />}
        </g>
      </svg>
    </span>
  )
}
