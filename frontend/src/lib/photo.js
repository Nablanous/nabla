// 사람이 고른 그림 파일 → 저장할 정사각 그림(data: URL). 에이전트의 얼굴과 프로젝트의 사진이 함께 쓴다. 읽을 수 없는 파일이면 던진다.
const SIDE = 160

/** 가운데를 채워 자른다. `whole` 이면 바탕이 투명한 그림(로고)은 자르지 않고 칸 안에 다 넣는다 */
export async function photoOf(file, { whole = false } = {}) {
  const url = URL.createObjectURL(file)
  try {
    const source = Object.assign(document.createElement('img'), { src: url })
    await source.decode()
    const { naturalWidth: width, naturalHeight: height } = source
    if (!width || !height) throw new Error('This picture has no size')
    const canvas = Object.assign(document.createElement('canvas'), { width: SIDE, height: SIDE })
    const context = canvas.getContext('2d', { willReadFrequently: true })
    context.imageSmoothingQuality = 'high'
    const draw = (scale) => {
      const [x, y] = [(SIDE - width * scale) / 2, (SIDE - height * scale) / 2]
      context.clearRect(0, 0, SIDE, SIDE)
      context.drawImage(source, x, y, width * scale, height * scale)
      return context.getImageData(Math.ceil(x) + 1, Math.ceil(y) + 1, 1, 1).data[3] === 0       // 그림의 모서리가 비었는가
    }
    if (!whole || !draw(SIDE / Math.max(width, height))) draw(SIDE / Math.min(width, height))
    return canvas.toDataURL('image/webp', 0.9)
  } finally {
    URL.revokeObjectURL(url)
  }
}
