// German defines the structure; en.ts is typed against it, so a missing
// translation breaks the build. `@ | { }` are special characters in vue-i18n
// messages and must be written as {'@'} etc.
const de = {
  shell: {
    language: 'Sprache',
  },
}

export type Messages = typeof de
export default de
