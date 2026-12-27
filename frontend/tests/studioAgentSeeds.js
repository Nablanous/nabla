// Studio › Agents 의 지어낸 하네스 목록(D769) - `GET /api/registry/studio-harnesses/catalog` 와 `GET /api/registry/harness/catalog` 의 답이다. CLI 를 부르지 않는다.
export const FLASH = { provider: 'deepseek-official', model: 'deepseek-flash', label: 'DeepSeek Flash (V4.1)', api_key_env: 'DEEPSEEK_API_KEY' }
const V4 = { provider: 'deepseek-official', model: 'deepseek-v4', label: 'DeepSeek V4', api_key_env: 'DEEPSEEK_API_KEY' }
const plugin = (id, group, disabled = false) => ({ id, name: `@deepseek-ai/dsh-${id}`, group, disabled, conditional: false, has_config: false })
export const DSH = {
  available: true, command: 'dsh', profile: 'headless', reason: '', max_skills: 3, permissions: ['read-only', 'workspace-write', 'danger-full-access'], model_presets: [FLASH, V4], provider_keys: {},
  knowledge: { souls: [], skills: [], rubrics: [] }, mcp: { supported: true, servers: [] }, groups: [{ key: 'tools', hint: 'what the model can call' }, { key: 'agent', hint: 'the loop itself' }],
  plugins: [plugin('tool-fs', 'tools'), plugin('tool-goal', 'tools', true), plugin('plan-mode', 'agent', true)],
  presets: [{ id: 'coder', name: 'Coder', description: 'Writes code', trust: 'bundled', skills: [], headless: { status: 'ok' }, broken: '' },
    { id: 'desk', name: 'Desk', description: '', trust: 'bundled', skills: [], headless: { status: 'fails' }, broken: '' }],
}
const TOOLS = ['Read', 'Grep', 'Glob', 'Edit', 'Write', 'Bash', 'WebSearch', 'WebFetch', 'Agent', 'Workflow', 'NotebookEdit', 'TodoWrite']
export const CATALOG = {
  harnesses: [['dsh', 'DeepSeek Harness', true], ['claude', 'Claude Code', true, ['claude-opus-5-6', 'claude-haiku-5-5']], ['codex', 'Codex', true, ['gpt-5.6']], ['gemini', 'Gemini CLI', false]]
    .map(([id, name, installed, models = []]) => ({ id, name, command: id, kind: 'cli_harness', tagline: '', installed, models, install_command: `npm install -g ${id}`, docs_url: 'https://example.test/docs' })),
  agents: [], knowledge: { souls: ['careful.md'], skills: [], rubrics: [] }, mcp: [{ id: 'sentry', transport: 'stdio', secret_env: [] }],
  options: {
    claude: { tools: TOOLS, permissions: ['default', 'acceptEdits', 'auto', 'dontAsk', 'plan', 'bypassPermissions'], efforts: ['', 'low', 'medium', 'high', 'max'], prompt_modes: ['append', 'replace'] },
    codex: { sandboxes: ['read-only', 'workspace-write', 'danger-full-access'], efforts: ['', 'low', 'medium', 'high', 'xhigh', 'max'], web_search: ['default', 'disabled', 'cached', 'live'], prompt_modes: ['append', 'replace'] },
    gemini: { approval_modes: ['default', 'auto_edit', 'yolo'] },
  },
}
