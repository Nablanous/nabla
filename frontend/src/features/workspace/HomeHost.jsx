// 화면 하나를 본인의 다른 컴퓨터(`home`, D885)에 세운다 - 안의 읽기와 쓰기는 그 컴퓨터로 가고, 얼굴도 그 컴퓨터의 것이다(D888). `home` 이 없으면 이 PC 다.
import { api, computerApi } from '../../api.js'
import { OtherPictures } from '../../components/AgentAvatar.jsx'
import { OtherTeams } from '../../components/cards/SavedTeamIcon.jsx'
import { useFacesThere } from './facesThere.js'
import { HomeComputer, HostApi } from './hostApi.js'

export default function HomeHost({ home, active = true, children }) {
  const faces = useFacesThere(home?.deviceId, active)
  return (
    <HostApi.Provider value={home ? computerApi(home.deviceId) : api}>
      <HomeComputer.Provider value={home}>
        <OtherPictures.Provider value={home ? faces.pictures : null}>
          <OtherTeams.Provider value={home ? faces : null}>{children}</OtherTeams.Provider>
        </OtherPictures.Provider>
      </HomeComputer.Provider>
    </HostApi.Provider>
  )
}
