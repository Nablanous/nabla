// 프로젝트의 사진(D813) - 올린 그림, 그 폴더의 아이콘, 이름의 첫 글자 순서다. 장식이다 - 이름은 곁의 글이 말하고, 글자는 CSS 가 그려 줄의 글(복사 · 찾기)에 섞이지 않는다.
import { useState } from 'react'
import { useProjectPicture } from '../lib/projectPictures.js'
import { letterFace } from '../lib/projects.js'

export default function ProjectFace({ id, name, size = 20 }) {
  const image = useProjectPicture(id)?.image
  const [broken, setBroken] = useState('')
  const box = { width: size, height: size }
  if (image && image !== broken) return <img src={image} alt="" draggable={false} className="project-face" style={box} onError={() => setBroken(image)} data-testid="project-face" />
  const { letter, color } = letterFace(id, name)
  return <span aria-hidden="true" className="project-face" style={{ ...box, fontSize: Math.round(size * 0.55), backgroundColor: color }} data-letter={letter} data-testid="project-face" />
}
