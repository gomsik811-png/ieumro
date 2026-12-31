/** 화면에 표시할 때만 한국어 마침표 뒤의 공백을 줄바꿈으로 바꾼다. */
export function sentenceLines(text: string) {
  return text.replace(/(?<=[가-힣])\.[ \t]+(?=\S)/g, '.\n')
}
