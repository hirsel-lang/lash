export const noteText = "The team meeting moved to Thursday.";
export const notesPrompt = `Use note_add once to save "${noteText}" After the tool returns, reply with SAVED.`;

export type NoteRow = [id: number, text: string];

export function gradeNotes(before: NoteRow[], after: NoteRow[], reply: string) {
  const prior = new Map(before);
  const current = new Map(after);
  const added = after.filter(([id]) => !prior.has(id));
  const preserved = before.every(([id, text]) => current.get(id) === text);
  return {
    saved: preserved && added.length === 1 && added[0][1] === noteText,
    repliedSaved: reply === "SAVED",
  };
}
