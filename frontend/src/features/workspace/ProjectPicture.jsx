// 방 머리의 프로젝트 사진(D813) - 누르면 내 그림으로 바꾼다. 올린 그림이 없으면 바로 파일을 고르고, 있으면 바꾸기와 거두기의 메뉴가 열린다.
import { useRef } from 'react'
import { api } from '../../api.js'
import ProjectFace from '../../components/ProjectFace.jsx'
import { IconTrash, IconUpload } from '../../components/icons.jsx'
import { photoOf } from '../../lib/photo.js'
import { showProjectPicture, useProjectPicture } from '../../lib/projectPictures.js'
import { useContextMenu } from '../../lib/useContextMenu.js'

/** `onError(오류, 하던 일)` 은 방의 머리 밑 한 줄이다 */
export default function ProjectPicture({ project, size = 24, onError }) {
  const id = project.project_id
  const chosen = useProjectPicture(id)?.chosen === true
  const file = useRef(null)
  const choose = () => file.current.click()
  const save = (picture) => api.saveProjectPicture(id, picture).then((next) => showProjectPicture(id, next.picture))
  const items = chosen ? [
    { id: 'change', label: 'Change picture', icon: IconUpload, onSelect: choose, testId: 'project-picture-change' },
    { id: 'remove', label: 'Remove picture', icon: IconTrash, onSelect: () => save(null).catch((e) => onError(e, 'remove the picture')), testId: 'project-picture-remove' },
  ] : null
  const menu = useContextMenu(items)
  const upload = async (event) => {
    const [picked] = event.target.files
    event.target.value = ''
    if (!picked) return
    let image
    try { image = await photoOf(picked, { whole: true }) } catch { onError(new Error('Try a PNG or JPEG'), 'read that picture'); return }
    save({ image }).catch((e) => onError(e, 'save the picture'))
  }
  return (
    <>
      <button type="button" className="face-button" aria-label="Change picture" title="Change picture" onClick={choose} {...(chosen ? menu.buttonProps(items, 'picture', { align: 'start' }) : {})} data-testid="project-picture">
        <ProjectFace id={id} name={project.name} size={size} />
      </button>
      <input ref={file} type="file" accept="image/*" hidden onChange={upload} data-testid="project-picture-file" />
      {menu.element}
    </>
  )
}
