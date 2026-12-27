// 방의 두 보기(D766) - Channel 과 Tasks 를 오가도 둘 다 그대로 산다: 고른 에이전트와 자리 · 읽던 곳 · Tasks 의 찾기와 거르기가 남는다. Tasks 는 처음 고를 때 만든다.
import { useState } from 'react'

/** `tasks` 는 보이는 동안만 읽는다(부르는 쪽이 그 `active` 에 보기를 건다) */
export default function RoomViews({ view, channel, tasks }) {
  const [opened, setOpened] = useState(view === 'tasks')
  if (view === 'tasks' && !opened) setOpened(true)
  return (
    <div className="room-main" data-testid="project-main">
      <div className="room-view" hidden={view !== 'channel'}>{channel}</div>
      {opened && <div className="room-view" hidden={view !== 'tasks'}><div className="room-tasks">{tasks}</div></div>}
    </div>
  )
}
