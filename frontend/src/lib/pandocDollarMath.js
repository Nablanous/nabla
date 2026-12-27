// `$` 한 쌍을 Pandoc 규칙으로만 수식으로 읽는 remark 플러그인.
//
// remark-math 는 `$` 두 개 사이를 무조건 수식으로 그린다. 그래서 가격이 두 번 든 문단("blended $20 … $1.5")이 통째로 하나의 수식이 되어
// 공백이 사라지고 글이 깨진다 — 설계 어시스턴트가 tps·가격을 인용하기 시작하면서 채팅에서 바로 드러났다. Pandoc 의 규칙은 이렇다:
// 여는 `$` 의 오른쪽은 공백이 아니어야 하고, 닫는 `$` 의 왼쪽은 공백이 아니며 바로 뒤가 숫자가 아니어야 한다("$20,000 and $30,000" 은 수식이 아니다).
// 이 규칙을 만족하는 짝만 수식이고, 나머지 `$` 는 글자 그대로 남는다. 두 개짜리(`$$…$$`)와 블록 수식은 remark-math 가 그대로 맡는다
// (`singleDollarTextMath: false`) — 이 파일은 한 개짜리 `$` 를 읽는 글 구성요소 하나만 더한다.
//
// micromark 의 토큰 이름(`mathText`·`mathTextSequence`·`mathTextData`)을 remark-math 와 똑같이 써서 mdast 변환(`mdast-util-math`)과
// rehype-katex 는 손대지 않는다. 의존성 없는 순수 ESM 이다(micromark 의 문자 코드만 쓴다).

const DOLLAR = 36
const BACKSLASH = 92
const SPACE = 32
const isLineEnding = (code) => code !== null && code < -2      // micromark 의 줄바꿈 코드: -5(CR)·-4(LF)·-3(CRLF)
const isBlank = (code) => code === SPACE || code === -2 || code === -1   // 공백·탭·가상 공백
const isDigit = (code) => code !== null && code >= 48 && code <= 57

function tokenize(effects, ok, nok) {
  let closer                  // 닫는 `$` 후보로 연 토큰 — 닫는 표지가 아니면 데이터로 바꾼다
  let afterBlank = false      // 방금 읽은 글자가 공백·줄바꿈이면 이어지는 `$` 는 닫는 `$` 가 될 수 없다
  return start

  function start(code) {
    effects.enter('mathText')
    effects.enter('mathTextSequence')
    effects.consume(code)
    return afterOpen
  }

  function afterOpen(code) {
    if (code === DOLLAR) return nok(code)                       // `$$` 는 remark-math 의 두 개짜리 몫이다
    effects.exit('mathTextSequence')
    if (code === null || isBlank(code) || isLineEnding(code)) return nok(code)      // 여는 `$` 의 오른쪽이 공백이면 수식이 아니다
    return between(code)
  }

  function between(code) {
    if (code === null) return nok(code)                          // 닫는 `$` 가 없다
    if (code === DOLLAR && !afterBlank) {                        // 왼쪽이 공백이 아닌 `$` 는 닫는 `$` 후보다
      closer = effects.enter('mathTextSequence')
      effects.consume(code)
      return afterClose
    }
    if (code === SPACE) {
      afterBlank = true
      effects.enter('space')
      effects.consume(code)
      effects.exit('space')
      return between
    }
    if (isLineEnding(code)) {
      afterBlank = true
      effects.enter('lineEnding')
      effects.consume(code)
      effects.exit('lineEnding')
      return between
    }
    if (code === DOLLAR) {                                       // 왼쪽이 공백인 `$` — 오른쪽이 글자면 다른 수식(또는 가격)의 여는 `$` 처럼 보인다
      effects.enter('mathTextData')
      effects.consume(code)
      afterBlank = false
      return afterInnerDollar
    }
    effects.enter('mathTextData')
    return data(code)
  }

  function afterInnerDollar(code) {
    // "$5 and $x$" 에서 첫 `$` 는 수식을 여는 것이 아니다 — 사이에 여는 것처럼 보이는 `$` 가 끼면 이 시도를 접고, 글자로 남긴 뒤 다음 `$` 에서 다시 읽는다
    if (code !== null && !isBlank(code) && !isLineEnding(code) && code !== DOLLAR) return nok(code)
    return data(code)
  }

  function data(code) {
    if (code === null || code === SPACE || isLineEnding(code) || (code === DOLLAR && !afterBlank)) {
      effects.exit('mathTextData')
      return between(code)
    }
    afterBlank = false
    effects.consume(code)
    return code === BACKSLASH ? escaped : data
  }

  function escaped(code) {                                       // `\$` — 수식 안에서도 `$` 를 글자로 쓸 수 있다
    if (code === null || code === SPACE || isLineEnding(code)) return data(code)
    effects.consume(code)
    return data
  }

  function afterClose(code) {
    // 닫는 `$` 의 바로 뒤가 숫자거나 또 `$` 면 닫는 표지가 아니다 — 글자로 받고 계속 읽는다
    if (code === DOLLAR || isDigit(code)) {
      closer.type = 'mathTextData'
      afterBlank = false
      return data(code)
    }
    effects.exit('mathTextSequence')
    effects.exit('mathText')
    return ok(code)
  }
}

// remark-math(micromark-extension-math)의 resolveMathText 와 같다 — 인접한 글·공백을 한 데이터 토큰으로 합친다.
function resolve(events) {
  let tailExitIndex = events.length - 4
  let headEnterIndex = 3
  let index
  let enter
  if (
    (events[headEnterIndex][1].type === 'lineEnding' || events[headEnterIndex][1].type === 'space') &&
    (events[tailExitIndex][1].type === 'lineEnding' || events[tailExitIndex][1].type === 'space')
  ) {
    index = headEnterIndex
    while (++index < tailExitIndex) {
      if (events[index][1].type === 'mathTextData') {
        events[tailExitIndex][1].type = 'mathTextPadding'
        events[headEnterIndex][1].type = 'mathTextPadding'
        headEnterIndex += 2
        tailExitIndex -= 2
        break
      }
    }
  }
  index = headEnterIndex - 1
  tailExitIndex++
  while (++index <= tailExitIndex) {
    if (enter === undefined) {
      if (index !== tailExitIndex && events[index][1].type !== 'lineEnding') enter = index
    } else if (index === tailExitIndex || events[index][1].type === 'lineEnding') {
      events[enter][1].type = 'mathTextData'
      if (index !== enter + 2) {
        events[enter][1].end = events[index - 1][1].end
        events.splice(enter + 2, index - enter - 2)
        tailExitIndex -= index - enter - 2
        index = enter + 2
      }
      enter = undefined
    }
  }
  return events
}

function previous(code) {
  // 앞 글자가 `$` 면(이스케이프된 것이 아니라면) 여기서 새 수식을 열지 않는다 — remark-math 와 같다
  return code !== DOLLAR || this.events[this.events.length - 1][1].type === 'characterEscape'
}

export const pandocDollarMath = { text: { [DOLLAR]: { tokenize, resolve, previous, name: 'mathText' } } }

export default function remarkPandocDollarMath() {
  const data = this.data()
  ;(data.micromarkExtensions || (data.micromarkExtensions = [])).push(pandocDollarMath)
}
