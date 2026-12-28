/** Approved rows of the audit: the selection on the page and what the server has stored. */

interface HasId { id: string }

/** What saving one section stores: its selection plus the stored approvals of all others. */
export function sectionApproval(
  rows: HasId[], section: HasId[], selected: ReadonlySet<string>, saved: ReadonlySet<string>,
): string[] {
  const inSection = new Set(section.map((row) => row.id))
  return rows.map((row) => row.id)
    .filter((id) => (inSection.has(id) ? selected : saved).has(id))
}

export function isChanged(rows: HasId[], selected: ReadonlySet<string>, saved: ReadonlySet<string>): boolean {
  return rows.some((row) => selected.has(row.id) !== saved.has(row.id))
}
