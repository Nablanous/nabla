// 얼굴이나 그림의 오른쪽 아래에 걸치는 로고의 크기(D769 · D810) - 특화 에이전트의 하네스 로고와 내 모델의 로고가 같은 규칙으로 선다(자리는 index.css 의 `.agent-harness` · `.model-logo`).
// 28px 아래의 그림에서는 로고가 읽히지 않아 0 이다 - 이름 옆이나 줄 앞에 따로 세운다
export const cornerLogo = (size) => (size < 28 ? 0 : Math.round(size * 0.18 + 7))
