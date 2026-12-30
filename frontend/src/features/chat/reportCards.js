// Chat 과 설정이 함께 쓰는 확인 화면(D897). 도구의 답은 번호로만 쓰고, 글과 확인값은 언제나 같은 응답에서 꺼낸다.
import { api } from '../../api.js'
import { readStore } from '../engine-chat/readStore.js'

export const canReview = (access) => access?.authenticated === true && access.via === 'session' && !access.remote
const LOCAL = { status: 'local' }
const FAILED = { status: 'failed' }
const OS = { windows: 'Windows', macos: 'macOS', linux: 'Linux' }

export function statusWord(row) {
  if (row.status === 'queued') return 'Sending'
  if (row.status === 'not_sent') return 'Not sent'
  if (row.status !== 'sent') return 'Review'
  if (row.state === 'planned') return 'Planned'
  if (row.state === 'closed') return 'Closed'
  if (row.state === 'fixed') return row.fixed_in ? `Fixed in ${row.fixed_in}` : 'Fixed'
  return 'Sent'
}

function display(detail, account, writable) {
  const { status, outgoing, excerpt, with_account: withAccount } = detail
  if (!outgoing && status === 'not_sent') return { status, title: 'Problem report' }
  const body = JSON.parse(outgoing)
  const { title, happened, expected, steps, workaround = '', app, agent } = body
  if (body.id !== detail.id || body.schema !== 1 || !title || typeof title !== 'string') return FAILED
  if (['sent', 'queued', 'not_sent'].includes(status)) return { status, title }
  if (status !== 'waiting' || (account != null && typeof account !== 'string') || !detail.digest || typeof detail.digest !== 'string'
      || !Array.isArray(steps) || !steps.every((step) => typeof step === 'string')
      || typeof withAccount !== 'boolean' || typeof excerpt?.available !== 'boolean' || typeof excerpt.on !== 'boolean'
      || excerpt.on !== (typeof body.excerpt === 'string') || (excerpt.on && !excerpt.available)
      || ![happened, expected, workaround, app?.version, app?.os, agent?.model ?? ''].every((s) => typeof s === 'string')) return FAILED
  const system = [`Nabla ${app.version}`, OS[app.os] || app.os, agent?.model].filter(Boolean).join(', ')
  return { status, title, happened, expected, steps, workaround, system, outgoing, writable,
    account, withAccount, available: excerpt.available, excerpt: body.excerpt ?? null }
}

export function reportsOf(client) {
  let access = null
  const watchers = new Set()
  const deciding = new Set()
  const refresh = (id) => { for (const read of watchers) read(id) }

  // 설정은 대화 없는 신고도 연다. Chat 에서는 이 대화에서 만든 것만 읽는다.
  function follow(id, threadId, settingsAccess) {
    const session = () => settingsAccess ?? access
    let timer
    const store = readStore(async () => {
      const owner = session()
      if (!owner?.authenticated || owner.via === 'account') return { view: LOCAL }
      try {
        const detail = await client.report(id)
        if (detail.id !== id) return { view: LOCAL }
        // Off 는 기다리던 신고의 글과 대화 번호를 함께 지운다.
        if (threadId !== null && detail.thread_id !== threadId && (detail.status !== 'not_sent' || detail.outgoing)) return { view: LOCAL }
        return await snapshot(detail)
      } catch (error) {
        if (error.status === 404) return { view: null }
        if (error.status === 403 || error.body?.detail === 'on_that_computer') return { view: LOCAL }
        return { view: FAILED }
      }
    })

    async function snapshot(detail) {
      // 계정과 함께 보낼 신고의 메일은 확인값과 한 응답에서 온 것만 보인다. 따로 읽으면 그 사이에 계정이 바뀐다.
      const account = detail.status !== 'waiting' ? null
        : detail.with_account ? detail.account : (await client.share()).account
      const view = display(detail, account, canReview(session()))
      return { view, digest: detail.digest }
    }

    const current = () => store.state.phase === 'failed' ? FAILED : store.state.data?.view
    const retry = () => store.refresh(true)
    const reload = (changed) => {
      if (changed === undefined || changed === id) void store.refresh(true, { quiet: changed !== undefined })
    }
    const subscribe = (notify) => {
      const stop = store.subscribe(() => {
        clearTimeout(timer)
        if (current()?.status === 'queued') timer = setTimeout(() => reload(id), 5000)
        notify()
      })
      watchers.add(reload)
      void store.refresh()
      return () => {
        stop()
        clearTimeout(timer)
        watchers.delete(reload)
      }
    }

    async function act(view, action) {
      const shown = store.state.data
      if (deciding.has(id) || view !== shown?.view || view?.status !== 'waiting' || !view.writable || !canReview(session())) return
      deciding.add(id)
      store.set({ ...shown, view: { ...view, busy: action, error: null } })
      try {
        if (action === 'send' || action === 'dismiss') {
          const result = action === 'send' ? await client.sendReport(id, shown.digest) : await client.dismissReport(id)
          if (result.id !== id || !['queued', 'sent', 'not_sent'].includes(result.status)) throw new Error()
          store.set({ view: { title: view.title, status: result.status } })
        } else {
          const patch = action === 'account' && view.account ? { with_account: !view.withAccount }
            : action === 'excerpt' && view.available ? { excerpt: view.excerpt === null } : null
          if (!patch) throw new Error()
          const detail = await client.editReport(id, patch)
          if (detail.id !== id || (threadId !== null && detail.thread_id !== threadId)) throw new Error()
          store.set(await snapshot(detail))
        }
        for (const read of watchers) if (read !== reload) read(id)
      } catch (error) {
        if (error.body?.detail === 'on_that_computer' || error.status === 403) {
          store.set({ view: LOCAL })
          return
        }
        // 보낸 답을 잃어도 다시 보내지 않는다. 서버에서 지금 상태를 읽고 새로 누르기를 기다린다.
        await store.refresh(true, { quiet: true })
        const next = store.state.data
        if (next?.view?.status === 'waiting') {
          const changed = error.status === 409 && error.body?.detail === 'changed'
          store.set({ ...next, view: { ...next.view, error: changed ? 'Report changed' : "Couldn't update report" } })
        }
      } finally {
        deciding.delete(id)
      }
    }
    return { current, subscribe, retry, act }
  }

  return { follow, refresh, setAccess(next) { access = next; refresh() } }
}

export const reportCards = reportsOf(api)
