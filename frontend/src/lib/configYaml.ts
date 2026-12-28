import {
  isCollection, isMap, isScalar, isSeq, parse, parseDocument, Scalar, stringify, visit, type Node, type Pair,
} from 'yaml'

type Config = Record<string, unknown>
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

// The server reads YAML 1.1, where a bare `no` or `12:30` is not a text.
const QUOTED = { lineWidth: 0, defaultStringType: 'QUOTE_DOUBLE' } as const
const read = (yaml: string): Config => parse(yaml, { version: '1.1', uniqueKeys: false })

/** Write keys and lists in the notation (`[a, b]` or one per line) the file used before. */
function copyStyle(from: unknown, to: unknown) {
  if (!isCollection(from) || !isCollection(to)) return
  to.flow = from.flow
  if (isMap(from) && isMap(to)) {
    for (const pair of to.items) {
      const old = from.items.find((entry) => isScalar(entry.key) && isScalar(pair.key)
        && String(entry.key.value) === String(pair.key.value))
      if (!old) continue
      if (isScalar(old.key) && isScalar(pair.key)) pair.key.type = old.key.type
      copyStyle(old.value, pair.value)
    }
  } else if (isSeq(from) && isSeq(to)) {
    const styles = new Map(from.items.map((item) => [isScalar(item) ? item.value : item, item]))
    for (const item of to.items) {
      const old = isScalar(item) ? styles.get(item.value) : undefined
      if (isScalar(item) && isScalar(old)) item.type = old.type
    }
  }
}

/**
 * Bring edited settings into the existing file: only top-level keys whose
 * value changed are replaced, everything else, comments included, stays as it
 * is. Keys missing in `after` are removed. Where that is not possible the file
 * is written anew without its comments, and `onRewrite` is called.
 */
export function applyConfigChanges(yaml: string, before: Config, after: Config, onRewrite?: () => void): string {
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])]
  const changed = keys.filter((key) => !same(before[key], after[key]))
  if (changed.length === 0) return yaml
  const plain = () => {
    onRewrite?.()
    return stringify(after, QUOTED)
  }

  const doc = parseDocument(yaml, { uniqueKeys: false })
  let anchors = false
  visit(doc, { Alias: () => { anchors = true } })
  // a replaced anchor would change every place that refers to it
  if (!isMap(doc.contents) || anchors) return plain()

  // lists below a key start at its own column or further in
  const indentSeq = !/^( *)[^\s#-][^\n]*:[ \t]*\n\1- /m.test(yaml)
  const render = (key: string, old?: unknown) => {
    const part = parseDocument('{}')
    const value = part.createNode(after[key]) as Node
    copyStyle(old, value)
    part.contents = part.createNode({}) as never
    ;(part.contents as unknown as { flow: boolean }).flow = false
    const name = new Scalar(key)
    name.type = 'PLAIN'
    part.set(name, value)
    return part.toString({ ...QUOTED, indentSeq, flowCollectionPadding: false }).trimEnd()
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
    const result = read(text)
    return same(result, sortLike(after, result)) ? text : plain()
  } catch {
    return plain()
  }
}

/** `value` with its top-level keys in the order of `model`. */
function sortLike(value: Config, model: Config): Config {
  return Object.fromEntries([...Object.keys(model ?? {}), ...Object.keys(value)]
    .filter((key) => key in value).map((key) => [key, value[key]]))
}
