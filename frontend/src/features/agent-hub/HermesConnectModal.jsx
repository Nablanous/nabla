// Hermes 연결 모달(D927) - 누를 때만 읽어 Agent Hub 첫 묶음에서 ConnectParts · HermesConnectCard 를 뺀다.
import { ConnectLogo, ConnectModal } from './connect/ConnectParts.jsx'
import HermesConnectCard from './connect/HermesConnectCard.jsx'

export default function HermesConnectModal({ initialStatus, onConnected, onDisconnected, onStatusChange, onClose }) {
  return (
    <ConnectModal
      testId="hub-hermes-connect-modal"
      logo={<ConnectLogo harness="hermes" />}
      title="Hermes"
      onClose={onClose}
    >
      <HermesConnectCard
        inline={false}
        initialStatus={initialStatus}
        onConnected={onConnected}
        onDisconnected={onDisconnected}
        onStatusChange={onStatusChange}
        onClose={onClose}
      />
    </ConnectModal>
  )
}
