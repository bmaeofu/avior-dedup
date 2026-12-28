import { expect, it } from 'vitest'
import { buildFlags } from './flags'

const base = {
  switches: { '--b': true, '--a': true, '--off': false },
  numbers: { '--n': ' 1 ', '--empty': ' ' },
  order: { switches: ['--a', '--off', '--b'], numbers: ['--n', '--empty'] },
  extra: '',
}

it('keeps the given order and leaves out what is not set', () => {
  expect(buildFlags({ ...base, style: 'separate' })).toEqual(['--a', '--b', '--n', '1'])
  expect(buildFlags({ ...base, style: 'equals' })).toEqual(['--a', '--b', '--n=1'])
})

it('puts free text last', () => {
  expect(buildFlags({ ...base, style: 'equals', more: ['--m=x'], extra: ' --e  2 ' }))
    .toEqual(['--a', '--b', '--n=1', '--m=x', '--e', '2'])
})
