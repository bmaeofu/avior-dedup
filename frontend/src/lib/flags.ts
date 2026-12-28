/** Options of a CLI module as its start form shows them. */
export interface NumberFlag { flag: string; label: string; initial: string; hint?: string }
export interface SwitchFlag {
  flag: string
  label: string
  initial?: boolean
  /** Only has an effect together with this flag. */
  requires?: string
}

/** Command line of a run: switches, numbers, `more`, then free text. */
export function buildFlags(input: {
  switches: Record<string, boolean>
  numbers: Record<string, string>
  order: { switches: string[]; numbers: string[] }
  /** `--flag 1` as two arguments or `--flag=1` as one. */
  style: 'separate' | 'equals'
  extra: string
  more?: string[]
}): string[] {
  const numbers = input.order.numbers.flatMap((flag) => {
    const value = (input.numbers[flag] ?? '').trim()
    if (!value) return []
    return input.style === 'equals' ? [`${flag}=${value}`] : [flag, value]
  })
  return [
    ...input.order.switches.filter((flag) => input.switches[flag]),
    ...numbers,
    ...(input.more ?? []),
    ...input.extra.trim().split(/\s+/).filter(Boolean),
  ]
}
