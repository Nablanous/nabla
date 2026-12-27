// 상류 이름이 시작할 수 있는 자리. 파서를 들이지 않아 엔진 웹의 빌드 설정(`apps/web/vite/nablaNative.ts`)도 쓴다.

/** Every place an upstream name can start: a word-boundary `t3`/`T3`, a camel `xT3`, `pingdotgg`. */
export const TRIGGER = /(?<![A-Za-z0-9])[tT]3(?![0-9])|(?<=[a-z])T3(?![0-9])|pingdotgg/g;
const QUICK = /[tT]3|pingdotgg/;

export function hasQuickTrigger(text: string): boolean {
  return QUICK.test(text);
}

export function hasTrigger(text: string): boolean {
  if (!QUICK.test(text)) return false;
  TRIGGER.lastIndex = 0;
  return TRIGGER.test(text);
}
