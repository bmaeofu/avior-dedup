import { expect, it } from 'vitest'
import { addLines, countMoves, selectedLines } from './planLines'

const HEADER = '# move_transcoded move plan — one set per line: <source-video>|<destination-dir>\n'
  + "# Disqualify a move by deleting its line or prefixing it with '#'.\n"

it('adds only lines that are missing', () => {
  expect(addLines(`${HEADER}/a.mkv|/tv\n`, `${HEADER}/a.mkv|/tv\n/b.mkv|/tv\n/b.mkv|/tv\n`))
    .toEqual({ text: `${HEADER}/a.mkv|/tv\n/b.mkv|/tv\n`, added: 1, present: 2 })
})

it('keeps the target when there is nothing new', () => {
  const target = `${HEADER}/a.mkv|/tv\n\n`
  expect(addLines(target, '/a.mkv|/tv')).toEqual({ text: target, added: 0, present: 1 })
})

it('does not bring back a line that was switched off with #', () => {
  expect(addLines('#/a.mkv|/tv\n# /b.mkv|/tv\n', '/a.mkv|/tv\n/b.mkv|/tv'))
    .toMatchObject({ added: 0, present: 2 })
})

it('takes over the header into an empty file', () => {
  expect(addLines('', `${HEADER}/a.mkv|/tv\n`)).toEqual({ text: `${HEADER}/a.mkv|/tv\n`, added: 1, present: 0 })
})

it('adds a line without a line break at the end', () => {
  expect(addLines('/a.mkv|/tv', '/b.mkv|/tv').text).toBe('/a.mkv|/tv\n/b.mkv|/tv\n')
})

it('takes whole lines for a partial selection', () => {
  const text = 'eins|x\nzwei|x\ndrei|x'
  expect(selectedLines(text, 2, 9)).toBe('eins|x\nzwei|x')
  expect(selectedLines(text, 8, 8)).toBe('')
})

it('does not take the next line when the selection ends at its start', () => {
  expect(selectedLines('eins|x\nzwei|x\ndrei|x', 0, 7)).toBe('eins|x')
})

it('counts moves without header and comments', () => {
  expect(countMoves(`${HEADER}/a|/tv\n#/b|/tv\n# nur Text\n\n  /c|/tv\nohne Ziel\n`)).toEqual({ active: 2, disabled: 1 })
  expect(countMoves('')).toEqual({ active: 0, disabled: 0 })
})

it('knows a recording by its source, also with a corrected target', () => {
  expect(addLines('/a.mkv|/tv/richtig\n# /b.mkv|/tv/richtig\n', '/a.mkv|/tv/falsch\n/b.mkv|/tv/falsch\n'))
    .toEqual({ text: '/a.mkv|/tv/richtig\n# /b.mkv|/tv/richtig\n', added: 0, present: 2 })
})

it('takes over the header once', () => {
  expect(addLines('', `${HEADER}\n${HEADER}/a|/tv\n`).text).toBe(`${HEADER}/a|/tv\n`)
})
