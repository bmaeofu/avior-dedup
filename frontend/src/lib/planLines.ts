/** Lines of a move plan: `<source>|<target>`, switched off with a leading `#`. */

const HEADER = '<source-video>|<destination-dir>'

/** The recording a line moves, whether it is switched off or not; null for anything else. */
function sourceOf(line: string): string | null {
  if (!line.includes('|') || line.includes(HEADER)) return null
  return line.trim().replace(/^[#\s]+/, '').split('|')[0].trim()
}

/** Append what is missing. A recording that is switched off or has another target counts as present. */
export function addLines(target: string, source: string): { text: string; added: number; present: number } {
  const known = new Set(target.split('\n').map(sourceOf))
  const fresh: string[] = []
  let added = 0
  let present = 0
  for (const line of source.split(/\r?\n/)) {
    const recording = sourceOf(line)
    if (recording === null) {
      // header and comments only start a new file
      if (!target.trim() && line.trim() && added === 0 && !fresh.includes(line)) fresh.push(line)
    } else if (known.has(recording)) {
      present++
    } else {
      known.add(recording)
      fresh.push(line)
      added++
    }
  }
  if (added === 0) return { text: target, added, present }
  const start = target.trimEnd()
  return { text: `${start ? `${start}\n` : ''}${fresh.join('\n')}\n`, added, present }
}

/** Whole lines touched by a selection. */
export function selectedLines(text: string, start: number, end: number): string {
  if (start >= end) return ''
  // a selection that ends right after a line break does not include the next line
  const last = text[end - 1] === '\n' ? end - 1 : end
  const from = text.lastIndexOf('\n', start - 1) + 1
  const to = text.indexOf('\n', last)
  return text.slice(start === 0 ? 0 : from, to < 0 ? undefined : to)
}

export function countMoves(text: string): { active: number; disabled: number } {
  const moves = text.split('\n').filter((line) => sourceOf(line) !== null)
  const disabled = moves.filter((line) => line.trimStart().startsWith('#')).length
  return { active: moves.length - disabled, disabled }
}
