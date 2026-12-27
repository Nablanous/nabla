// 저장의 문(lib/saveGate.js) - 스킬 편집기가 저장이 도는 동안 칸을 잠그고, 저장 뒤의 일이 끝날 때까지 기다리는 근거다(features/repository/SkillEditor.jsx).
// 옛 판은 요청이 도는 동안에도 칸을 받았고, 저장 뒤의 목록 다시 읽기를 기다리지 않고 잠금을 풀었다 - 그사이 친 글은 편집기가 닫히며 사라졌다.
import assert from 'node:assert/strict'
import test, { describe } from 'node:test'
import { saveGate } from '../../src/lib/saveGate.js'

// 바깥에서 끝내는 약속 - 요청과 저장 뒤의 일을 시험이 원하는 때에 끝낸다
function deferred() {
  let resolve, reject
  const promise = new Promise((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}
const tick = () => new Promise((resolve) => setImmediate(resolve))

// 편집기의 모형 - 칸은 문 뒤의 setter 로만 바뀌고, 저장은 요청을 보낸 뒤 `onSaved` 가 끝나기를 기다린다(SkillEditor 의 save 와 같은 순서)
function editor({ request, afterSave }) {
  const gate = saveGate()
  const state = { title: 'Unit check', touched: true, saving: false, posts: [] }
  const applyTitle = (next) => { state.title = typeof next === 'function' ? next(state.title) : next }
  const applyTouched = (next) => { state.touched = next }
  const type = gate.guard(applyTitle)
  const touch = gate.guard(applyTouched)
  const save = () => gate.run(async () => {
    state.saving = true
    try {
      state.posts.push(state.title)
      const skill = await request(state.title)
      applyTouched(false)
      await afterSave(skill)
      return true
    } catch { return false }
    finally { state.saving = false }
  })
  return { gate, state, save, typeInto: (text) => { touch(true); type((title) => title + text) } }
}

describe('the gate itself', () => {
  test('it is closed from the call until the task and everything it awaits have finished', async () => {
    const gate = saveGate()
    const request = deferred()
    const after = deferred()
    const steps = []
    assert.equal(gate.busy(), false)
    const done = gate.run(async () => { steps.push('request'); await request.promise; steps.push('after'); await after.promise; return 'saved' })
    assert.equal(gate.busy(), true)            // 부른 그 틱에 이미 닫혀 있다 - 화면 상태가 바뀌기를 기다리지 않는다
    await tick()
    assert.deepEqual(steps, ['request'])
    request.resolve()
    await tick()
    assert.deepEqual(steps, ['request', 'after'])
    assert.equal(gate.busy(), true)            // 요청은 끝났지만 저장 뒤의 일이 아직이다
    after.resolve()
    assert.equal(await done, 'saved')
    assert.equal(gate.busy(), false)
  })

  test('a second save while one runs joins it instead of starting another', async () => {
    const gate = saveGate()
    const request = deferred()
    let started = 0
    const task = async () => { started += 1; await request.promise; return true }
    const first = gate.run(task)
    const second = gate.run(task)
    assert.equal(first, second)
    await tick()
    assert.equal(started, 1)
    request.resolve()
    assert.deepEqual(await Promise.all([first, second]), [true, true])
    assert.equal(started, 1)
  })

  test('the task starts with the gate already closed, so a save pressed from inside it does not start a second one', async () => {
    const gate = saveGate()
    let started = 0
    let inner = null
    let seen = null
    // 안에서의 Save 는 한 번만 누른다 - 문이 열려 있었다면 둘째 저장이 시작되고(started 2), 끝없이 이어지지는 않는다
    const task = async () => { started += 1; if (started === 1) { seen = gate.busy(); inner = gate.run(task) } return 'once' }
    const outer = gate.run(task)
    assert.equal(await outer, 'once')
    await tick()
    assert.equal(seen, true)
    assert.equal(inner, outer)
    assert.equal(started, 1)
  })

  test('it opens again after a save that failed or threw', async () => {
    const gate = saveGate()
    assert.equal(await gate.run(async () => false), false)
    assert.equal(gate.busy(), false)
    await assert.rejects(gate.run(async () => { throw new Error('offline') }), /offline/)
    assert.equal(gate.busy(), false)
    await assert.rejects(gate.run(() => { throw new Error('sync') }), /sync/)   // 약속을 내기 전에 던져도 문이 닫힌 채 남지 않는다
    assert.equal(gate.busy(), false)
    assert.equal(await gate.run(async () => 'again'), 'again')
  })

  test('a guarded setter drops what arrives while saving and passes values and updaters otherwise', async () => {
    const gate = saveGate()
    const request = deferred()
    let value = 'a'
    const set = gate.guard((next) => { value = typeof next === 'function' ? next(value) : next })
    set('b')
    set((v) => v + 'c')
    assert.equal(value, 'bc')
    const done = gate.run(() => request.promise)
    set('lost')
    set((v) => v + '-lost')
    assert.equal(value, 'bc')
    request.resolve()
    await done
    set((v) => v + 'd')
    assert.equal(value, 'bcd')
  })
})

describe('a skill editor saving through the gate', () => {
  test('typing during the request and during the list refresh is refused, and the editor stays clean', async () => {
    const request = deferred()
    const refresh = deferred()
    const ui = editor({ request: () => request.promise, afterSave: () => refresh.promise })
    const done = ui.save()
    await tick()
    assert.equal(ui.state.saving, true)
    ui.typeInto(' - typed while the request ran')
    assert.equal(ui.state.title, 'Unit check')
    request.resolve({ name: 'unit_check' })
    await tick()
    // 요청은 끝났다 - 옛 판은 여기서 잠금을 풀어, 목록을 다시 읽는 동안 친 글을 받고는 편집기를 닫으며 버렸다
    assert.equal(ui.state.touched, false)
    assert.equal(ui.state.saving, true)
    ui.typeInto(' - typed while the list was read again')
    assert.equal(ui.state.title, 'Unit check')
    assert.equal(ui.state.touched, false)      // 고친 표지도 다시 서지 않는다 - 떠남 보호가 물을 것이 없다
    refresh.resolve()
    assert.equal(await done, true)
    assert.equal(ui.state.saving, false)
    ui.typeInto('!')
    assert.equal(ui.state.title, 'Unit check!')
  })

  test('Save pressed again during the list refresh does not write the skill a second time', async () => {
    const request = deferred()
    const refresh = deferred()
    const ui = editor({ request: () => request.promise, afterSave: () => refresh.promise })
    const first = ui.save()
    await tick()
    request.resolve({ name: 'unit_check' })
    await tick()
    const again = ui.save()                    // 떠남 보호의 Save · 빠른 두 번 누르기
    assert.equal(again, first)
    refresh.resolve()
    assert.deepEqual(await Promise.all([first, again]), [true, true])
    assert.deepEqual(ui.state.posts, ['Unit check'])
  })

  test('the save does not report success before what follows it has finished', async () => {
    const refresh = deferred()
    const order = []
    const ui = editor({ request: async () => ({ name: 'unit_check' }), afterSave: async () => { await refresh.promise; order.push('returned to the detail view') } })
    const done = ui.save().then((ok) => { order.push(`leave guard continues: ${ok}`) })
    await tick()
    assert.deepEqual(order, [])
    refresh.resolve()
    await done
    // 떠남 보호의 Save 는 이 값을 받은 뒤에 사람이 가려던 곳으로 간다 - 저장 뒤의 일이 그 뒤에 끝나면 화면을 되돌린다
    assert.deepEqual(order, ['returned to the detail view', 'leave guard continues: true'])
  })

  test('a failed request reopens the editor with what was typed before the save', async () => {
    const request = deferred()
    const ui = editor({ request: () => request.promise, afterSave: async () => {} })
    const done = ui.save()
    await tick()
    request.reject(new Error('409'))
    assert.equal(await done, false)
    assert.equal(ui.state.touched, true)
    ui.typeInto(' v2')
    assert.equal(ui.state.title, 'Unit check v2')
    assert.deepEqual(ui.state.posts, ['Unit check'])
  })
})
