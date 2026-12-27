// 설치된 CLI의 등록·켜기·기본 선택과 공식 설치 안내. 설치 명령은 서버의 고정 표에서만 온다. Providers › Advanced 의 앞부분이다(다시 찾기는 그 화면의 머리가 한다).
// 상태 칩을 세우지 않는다 - 켜짐은 스위치가, 깔린 자리 · 기본은 흐린 낱말이 말하고, 아직 깔리지 않은 것은 묶음 제목(`Available to install`)이 말한다. 기본으로 정하기와 공식 사이트는 줄의 ⋯ 다.
// 서버 문장(오류 · 훑기 경고)과 설치 경로에는 사용자 폴더째 메일이 들 수 있다 - 글 속 주소만 가린 글로(D703)
import { useContext, useState } from 'react'
import { PaneShown } from '../../../lib/paneShown.js'
import { useCatalog } from './useCatalog.js'
import { catalogScopeChecked } from './connectModel.js'
import { api } from '../../../api.js'
import { refreshRegistry } from '../../../lib/liveData.js'
import { studioError } from '../../../lib/studioError.js'
import ActivityIndicator from '../../../components/ActivityIndicator.jsx'
import ErrorState from '../../../components/ui/ErrorState.jsx'
import { PrivateInline } from '../../../components/PrivateText.jsx'
import HarnessLogo from '../../../components/HarnessLogo.jsx'
import SearchField from '../../../components/SearchField.jsx'
import Switch from '../../../components/Switch.jsx'
import MoreButton from '../../../components/layout/MoreButton.jsx'
import StudioError from '../../../components/studio/StudioError.jsx'
import InstallCard from './InstallCard.jsx'
import Accounts from '../../accounts/Accounts.jsx'

const site = (r) => r.website && { id: 'site', label: 'Official site ↗', onSelect: () => window.open(r.website, '_blank', 'noopener,noreferrer') }

export default function AgentCatalog({ providerLogin = null, catalogRead = null, statusPresent = [], accountStatuses = null, onRefreshCatalog = null }) {
  const visible = useContext(PaneShown)
  const ownCatalog = useCatalog(!catalogRead, visible)
  const { catalog, phase, error: readError, load, beginWrite } = catalogRead || ownCatalog
  const refreshCatalog = onRefreshCatalog || ((options) => load(true, options))
  const [error, setError] = useState(null)
  const [changing, setBusy] = useState(false)
  const busy = changing || phase === 'checking'
  const [query, setQuery] = useState('')
  const [distro, setDistro] = useState('')
  const [terminal, setTerminal] = useState(null)
  const normalize = (value) => ({ ...value,
    installed: Array.isArray(value?.installed) ? value.installed : [],
    available: Array.isArray(value?.available) ? value.available : [],
    distros: Array.isArray(value?.distros) ? value.distros : [],
    errors: Array.isArray(value?.errors) ? value.errors : [],
  })
  const data = catalog ? normalize(catalog) : null
  // `throwError` 는 오류를 부른 쪽에 넘긴다(폼이 자기 안에 오류 글을 보이고 싶을 때) - 맨 위 배너를 쓰지 않는다
  const change = async (request, { throwError = false } = {}) => {
    setBusy(true); setError(null)
    const applySnapshot = beginWrite()
    try {
      if (!applySnapshot(await request())) await load(true)
      await refreshRegistry(true)
      return true
    }
    catch (e) { if (throwError) throw e; setError(studioError(e, { doing: 'save the agent settings' })) }
    finally { setBusy(false) }
  }
  const matches = (r) => !query.trim() || r.name.toLowerCase().includes(query.trim().toLowerCase())
  const distros = data?.distros || []
  const chosenDistro = distros.includes(distro) ? distro : distros[0] || ''
  const presenceKnown = phase === 'ready' && Array.isArray(catalog?.installed) && Array.isArray(catalog?.available)
    && catalogScopeChecked(catalog)
  const canInstall = (r) => presenceKnown && !statusPresent.includes(r.id)
    && (r.install || catalogScopeChecked(catalog, chosenDistro))
  const scanError = readError && studioError(readError, { doing: 'load the agents' })
  const installed = data?.installed.filter(matches) || []
  const available = data?.available.filter((r) => r.id === terminal?.row.id || matches(r)) || []
  // 탐지가 먼저 실행 파일을 찾거나 검색어가 바뀌어도 설치 카드는 사람이 닫을 때까지 같은 자리에 둔다.
  if (terminal && !available.some((r) => r.id === terminal.row.id)) available.push(terminal.row)
  const availableTitle = presenceKnown ? (data?.available.some((r) => statusPresent.includes(r.id)) ? 'Installation status' : 'Available to install') : phase === 'checking' ? 'Checking installation' : 'Installation unknown'
  return (
    <section className="flex flex-col gap-4" aria-label="Agents on this computer" data-testid="agent-catalog">
      <SearchField value={query} onChange={setQuery} label="Search agents" placeholder="Search agents" />
      <StudioError error={error} />
      {!catalogRead && scanError && (
        <StudioError error={scanError} onRetry={() => refreshCatalog()} testId="agent-catalog-error" />
      )}
      {busy && !data && <ActivityIndicator label="Detecting agents" className="text-sm text-dim" />}
      {data?.errors.length > 0 && <ErrorState title="Some tools could not be checked."
        detail={<PrivateInline text={data.errors.join('\n')} />} testId="agent-catalog-partial-error" />}
      {data && (
        <section aria-label="Installed">
          <h3 className="section-title">Installed</h3>
          {data.installed.length === 0 && presenceKnown && !statusPresent.length && <p className="text-sm text-dim">No agents found</p>}
          <div className="settings-group">
            {installed.map((r) => (
              <div key={`${r.id}:${r.distro || 'local'}`} data-testid="installed-agent">
                <div className="settings-row">
                  <div className="flex min-w-0 flex-1 items-center gap-3">
                    <HarnessLogo agentRef={r.id} size={22} />
                    <div className="settings-row-text">
                      <div className="settings-row-title truncate">{r.name}</div>
                      <div className="settings-row-desc break-all">{r.location}{data.successors?.[r.id] && ` · Now ${data.successors[r.id].name}`}{r.path && <>{' · '}<PrivateInline text={r.path} /></>}</div>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {r.default && <span className="status-text">Default</span>}
                    <Switch checked={r.enabled} disabled={busy} aria-label={`${r.name} ${r.location} enabled`}
                      onChange={(on) => change(() => api.setCatalogEnabled(r.id, r.distro, on))} />
                    {/* 아직 등록 전이면(켜면 등록된다) Set default 가 꺼지고 그 까닭은 툴팁이다 */}
                    <MoreButton label={`More actions for ${r.name} ${r.location}`} items={[
                      !r.default && { id: 'set-default', label: 'Set default', disabled: busy || !r.enabled || !r.agent_id, title: r.agent_id ? undefined : 'Enable to register in Nabla',
                        onSelect: () => change(() => api.setCatalogDefault(r.agent_id)) },
                      site(r),
                    ].filter(Boolean)} />
                  </div>
                </div>
                {r.accounts_supported && <Accounts row={r} busy={busy} change={change} providerLogin={providerLogin} accountStatuses={accountStatuses} />}
              </div>
            ))}
          </div>
        </section>
      )}
      {data && available.length > 0 && (
        <section aria-label={availableTitle}>
          <div className="flex items-center gap-3">
            <h3 className="section-title min-w-0 flex-1">{availableTitle}</h3>
            {data.available.some((r) => r.wsl_install) && (
              <div className="mb-2 flex items-center gap-2 text-xs text-dim">
                <span>Unix installers</span>
                {distros.length > 0 ? <select className="input w-auto text-xs" aria-label="Install in WSL" value={chosenDistro}
                  onChange={(e) => setDistro(e.target.value)}>{distros.map((d) => <option key={d} value={d}>WSL {d}</option>)}</select> :
                  <a className="link-btn" href="https://learn.microsoft.com/windows/wsl/install" target="_blank" rel="noreferrer">Set up WSL ↗</a>}
              </div>
            )}
          </div>
          <div className="settings-group">
            {available.map((r) => {
              const note = statusPresent.includes(r.id) ? 'Rescan to find where it is installed' : r.note
              return (
                <div key={r.id} data-testid="available-agent">
                  <div className="settings-row">
                    <div className="flex min-w-0 flex-1 items-center gap-3">
                      <HarnessLogo agentRef={r.id} size={22} />
                      <div className="settings-row-text">
                        <div className="settings-row-title truncate">{r.name}</div>
                        {note && <div className="settings-row-desc">{note}</div>}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {terminal?.row.id !== r.id && canInstall(r) && (r.install || r.wsl_install) && <button className="btn-secondary btn-sm"
                        disabled={busy || (!r.install && !chosenDistro)} title={r.install || r.wsl_install}
                        onClick={() => setTerminal({ row: r, typed: r.install ? null : { command: r.wsl_install, installerId: r.id, distro: chosenDistro } })}>Install</button>}
                      <MoreButton label={`More actions for ${r.name}`} items={[site(r)].filter(Boolean)} />
                    </div>
                  </div>
                  {/* 줄 안의 설치 카드(D699 1) - 이 PC 의 문장은 서버가 고정 표로 돌리고(Run install 이 동의), WSL 의 unix 문장은 셸에 쳐 두고 Enter 는 사람이다 */}
                  {terminal?.row.id === r.id && (
                    <InstallCard harnessId={r.id} name={r.name} website={r.website}
                      typed={terminal.typed}
                      onDone={() => refreshCatalog({ source: 'install' })} onClose={() => setTerminal(null)} />
                  )}
                </div>
              )
            })}
          </div>
        </section>
      )}
    </section>
  )
}
