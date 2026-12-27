import { IconX } from '../../components/icons.jsx'
import { IconButton, Modal } from '../../components/ui/index.js'
import ConnectApps from './ConnectApps.jsx'

export default function ConnectAppsWindow({ agentId, appId, onClose }) {
  return (
    <Modal onClose={onClose} label="Connect Apps" size="lg" className="relative flex h-[85vh] max-h-[760px] flex-col pt-11 max-sm:px-5 sm:px-8">
      <IconButton label="Close" icon={IconX} size="md" onClick={onClose} className="absolute right-2 top-2" />
      <ConnectApps agentId={agentId} appId={appId} focusSearch />
    </Modal>
  )
}
