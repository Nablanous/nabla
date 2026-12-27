// 바깥 첨부 변경과 열린 작업본을 합치되 같은 첨부 배열의 충돌은 보존한다.
import { test, expect } from '@playwright/test'
import { conflictPlaces, mergeDocuments, sameDocument } from '../src/lib/repositoryMerge.js'

test('merges independent nodes and rejects a shared attachment edit', () => {
  const base = { meta: { id: 'sample', name: 'Before' }, graph: { nodes: [{ id: 'one', evals: [] }, { id: 'two', evals: [] }] }, base_version: 'old' }
  const local = structuredClone(base)
  local.meta.name = 'Local name'; local.graph.nodes[0].evals = ['local_check']
  const remote = structuredClone(base)
  remote.graph.nodes[1].evals = ['remote_check']; remote.base_version = 'new'
  const result = mergeDocuments(base, local, remote)
  expect(result.conflicts).toEqual([])
  expect(result.document.meta.name).toBe('Local name')
  expect(result.document.graph.nodes.map((n) => n.evals)).toEqual([['local_check'], ['remote_check']])
  expect(result.document.base_version).toBe('new')
  remote.graph.nodes[0].evals = ['competing_check']
  expect(mergeDocuments(base, local, remote).conflicts).toEqual(['graph.nodes.one.evals'])
})

test('deleting a node while another editor changes it requires a decision', () => {
  const base = { graph: { nodes: [{ id: 'one', evals: [] }] } }
  const local = { graph: { nodes: [] } }
  const remote = { graph: { nodes: [{ id: 'one', evals: ['check'] }] } }
  expect(mergeDocuments(base, local, remote).conflicts).toEqual(['graph.nodes.one'])
})

test('a conflict names the node and the part that both versions changed', () => {
  const titles = new Map([['n1', 'Reviewer'], ['n1.sub', 'Writer']])
  expect(conflictPlaces(['graph.nodes.n1.role_prompt', 'graph.nodes.n1.sub.evals', 'graph.nodes.n1', 'meta.name'], titles))
    .toEqual(['Reviewer: role_prompt', 'Writer: evals', 'Reviewer', 'meta.name'])
})

test('key order alone is not a dirty document or a conflicting edit', () => {
  const base = { meta: { id: 'sample', name: 'Before' }, repository_bundles: ['kit'], base_version: 'old' }
  const local = { base_version: 'old', repository_bundles: ['kit'], meta: { name: 'Before', id: 'sample' } }
  expect(sameDocument(base, local)).toBe(true)
  const remote = { ...base, meta: { ...base.meta, name: 'After' }, base_version: 'new' }
  const result = mergeDocuments(base, local, remote)
  expect(result.conflicts).toEqual([])
  expect(result.document.meta.name).toBe('After')
  expect(sameDocument(['first', 'second'], ['second', 'first'])).toBe(false)
})
