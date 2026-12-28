import {
  isCollection, isMap, isScalar, isSeq, parse, parseDocument, stringify, visit, type Node, type Pair,
} from 'yaml'

type Config = Record<string, unknown>
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** Write lists in the notation (`[a, b]` or one per line) the file used before. */
function copyStyle(from: unknown, to: unknown) {
  if (!isCollection(from) || !isCollection(to)) return
  to.flow = from.flow
  if (isMap(from) && isMap(to)) {
    for (const pair of to.items) copyStyle(from.get(pair.key, true), pair.value)
  } else if (isSeq(from) && isSeq(to)) {
    to.items.forEach((item, i) => copyStyle(from.items[i], item))
  }
}

/**
 * Bring edited settings into the existing file: only top-level keys whose
 * value changed are replaced, everything else, comments included, stays as it
 * is. Keys missing in `after` are removed.
 */
export function applyConfigChanges(yaml: string, before: Config, after: Config): string {
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])]
  const changed = keys.filter((key) => !same(before[key], after[key]))
  if (changed.length === 0) return yaml
  const plain = () => stringify(after, { lineWidth: 0 })

  const doc = parseDocument(yaml)
  let anchors = false
  visit(doc, { Alias: () => { anchors = true } })
  // a replaced anchor would change every place that refers to it
  if (!isMap(doc.contents) || anchors) return plain()

  const render = (key: string, old?: unknown) => {
    const part = parseDocument('{}')
    const value = part.createNode(after[key]) as Node
    copyStyle(old, value)
    part.contents = part.createNode({}) as never
    ;(part.contents as unknown as { flow: boolean }).flow = false
    part.set(key, value)
    return part.toString({ lineWidth: 0, flowCollectionPadding: false }).trimEnd()
  }

  let text = yaml
  const pairs = doc.contents.items as Pair<Node, Node | null>[]
  // from the end, so that the positions of earlier keys stay valid
  for (const pair of [...pairs].reverse()) {
    const key = String(isScalar(pair.key) ? pair.key.value : pair.key)
    const start = pair.key.range![0]
    const end = (pair.value?.range ?? pair.key.range!)[1]
    if (!(key in after)) {
      const lineEnd = text.indexOf('\n', text[end - 1] === '\n' ? end - 1 : end)
      text = text.slice(0, start) + (lineEnd < 0 ? '' : text.slice(lineEnd + 1))
    } else if (changed.includes(key)) {
      const gap = /\s*$/.exec(text.slice(start, end))![0]
      text = text.slice(0, start) + render(key, pair.value) + gap + text.slice(end)
    }
  }
  const known = new Set(pairs.map((pair) => String(isScalar(pair.key) ? pair.key.value : pair.key)))
  for (const key of changed) {
    if (key in after && !known.has(key)) text = `${text.trimEnd()}\n${render(key)}\n`
  }

  // the values matter more than the comments
  try {
    return same(parse(text), JSON.parse(JSON.stringify(sortLike(after, parse(text))))) ? text : plain()
  } catch {
    return plain()
  }
}

/** `value` with its top-level keys in the order of `model`. */
function sortLike(value: Config, model: Config): Config {
  return Object.fromEntries([...Object.keys(model ?? {}), ...Object.keys(value)]
    .filter((key) => key in value).map((key) => [key, value[key]]))
}
