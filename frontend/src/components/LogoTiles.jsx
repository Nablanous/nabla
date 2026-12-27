// 로고와 이름의 타일들(D769) - 어디에서 돌릴지(Studio 의 새 에이전트) · 무엇을 이을지(Providers 의 더하기, 첫 설정) 고르는 화면이 같이 쓴다.

/** 두 줄이 되면 줄마다 비슷하게 나뉘는 칸 수 */
const columnsOf = (count) => (count <= 6 ? count : Math.ceil(count / Math.ceil(count / 5)))

/** `items` - `{ id, name, logo, title, off, note }`. `off` 는 이 PC 에 아직 없는 것이라 흐리다. `note` 는 이름 아래의 흐린 한 줄이다. 단추의 시험 id 는 `testId` 뒤에 항목의 id 를 붙인 것이다.
 *  `small` - 이름이 작은 로고 곁에 서는 낮은 타일이다. 수가 많은 묶음이 쓴다 · `start` - 가운데가 아니라 왼쪽부터 선다 */
export default function LogoTiles({ items, onPick, testId, small = false, start = false }) {
  return (
    <div className="logo-tiles" data-small={small || undefined} data-start={start || undefined} style={small ? undefined : { maxWidth: `${columnsOf(items.length) * 8.75}rem` }}>
      {items.map((item) => (
        <button key={item.id} type="button" className="logo-tile" data-missing={item.off ? '' : undefined} title={item.title || undefined} onClick={() => onPick(item.id)} data-testid={`${testId}-${item.id}`}>
          {item.logo}<span>{item.name}{item.note && <span className="logo-tile-note">{item.note}</span>}</span>
        </button>
      ))}
    </div>
  )
}
