// 지식 그래프의 그림(React · DOM 없음 - 캔버스의 2D 맥락 하나만 받는다). 동그란 점과 가는 줄기뿐이고 글은 한 자도 그리지 않는다 -
// 가리킨 점의 이름은 화면의 이름표가 맡는다. 기억은 또렷한 점, 개념은 한 단 흐린 점이고 많이 이어진 점일수록 크다.

const FADED = 0.16                // 무언가를 가리키거나 찾는 동안 나머지 점이 물러나는 만큼
const FADED_STEM = 0.3            // 줄기는 원래 옅으니 그 몇 할로 준다
const TOPIC = 0.52                // 개념의 점
const LEAST = 2.2                 // 멀리서 봐도 점은 이보다 작아지지 않는다(px)

const mix = (from, to, t) => from + (to - from) * t

/** 줄기의 진하기 - 붐빌수록 옅어야 겹친 줄기가 뭉치지 않는다 */
export const stemAlpha = (count) => Math.min(0.6, Math.max(0.26, 0.72 - Math.log10(Math.max(1, count)) * 0.16))

/** `focus` 는 가리킨 노드의 id 이고 `lit`(0..1)은 거기까지 온 만큼이다 - 갑자기 번쩍이지 않게 화면이 조금씩 올린다. `matched` 는 찾은 것들(없으면 null)이다. */
export function drawGraph(ctx, { nodes, links, camera, palette, width, height, dpr = 1, focus = null, lit = 0, neighbors = null, matched = null }) {
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, width, height)
  ctx.setTransform(dpr * camera.scale, 0, 0, dpr * camera.scale, dpr * camera.tx, dpr * camera.ty)
  const px = 1 / camera.scale
  const stem = stemAlpha(links.length)

  const stems = (rows, alpha, color = palette.mut, wide = 1) => {
    if (!rows.length) return
    ctx.globalAlpha = alpha
    ctx.strokeStyle = color
    ctx.lineWidth = wide * px
    ctx.beginPath()
    for (const l of rows) {
      ctx.moveTo(l.sourceNode.x, l.sourceNode.y)
      ctx.lineTo(l.targetNode.x, l.targetNode.y)
    }
    ctx.stroke()
  }
  // 먼저 바탕색으로 덮어 흐린 점 밑으로 줄기가 비치지 않는다
  const dots = (rows, alphaOf, color = palette.mut) => {
    for (const n of rows) {
      ctx.beginPath()
      ctx.arc(n.x, n.y, Math.max(n.r, LEAST * px), 0, Math.PI * 2)
      ctx.globalAlpha = 1
      ctx.fillStyle = palette.bg
      ctx.fill()
      ctx.globalAlpha = alphaOf(n)
      ctx.fillStyle = color
      ctx.fill()
    }
  }
  const own = (n) => (n.node_type === 'concept' ? TOPIC : 1)
  // 물러나는 것부터 그리고 그 위에 또렷한 줄기와 점을 얹는다 - 흐린 점이 가리킨 것의 줄기를 끊지 않는다
  const layer = (isLit, linkLit, back, front) => {
    stems(links.filter((l) => !linkLit(l)), back.stem)
    dots(nodes.filter((n) => !isLit(n)), back.dot)
    stems(links.filter(linkLit), front.stem, front.color, front.wide)
    dots(nodes.filter(isLit), front.dot, front.fill)
  }

  if (focus) {
    const shown = (n) => (matched && !matched.has(n.id) ? FADED : own(n))
    layer(
      (n) => n.id === focus || neighbors?.has(n.id),
      (l) => l.sourceNode.id === focus || l.targetNode.id === focus,
      { stem: stem * mix(matched ? FADED_STEM : 1, FADED_STEM, lit), dot: (n) => mix(shown(n), Math.min(shown(n), FADED), lit) },
      { stem: mix(stem, 0.9, lit), color: lit > 0.5 ? palette.acc : palette.mut, wide: mix(1, 1.4, lit), dot: (n) => mix(shown(n), own(n), lit) },
    )
    dots(nodes.filter((n) => n.id === focus), (n) => mix(shown(n), 1, lit), palette.acc)
  } else if (matched) {
    layer(
      (n) => matched.has(n.id),
      (l) => matched.has(l.sourceNode.id) && matched.has(l.targetNode.id),
      { stem: stem * FADED_STEM, dot: () => FADED },
      { stem, dot: () => 1, fill: palette.acc },
    )
  } else {
    stems(links, stem)
    dots(nodes, own)
  }
  ctx.globalAlpha = 1
}
