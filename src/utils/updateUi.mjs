/** The release notes for the update dialog, in the UI language. GitHub notes carry English first and the Russian half in a
 *  <details> block; the lines come back as {kind: 'h' | 'li' | 'p', parts: [{text, bold}]} without markdown marks. */
export function releaseNoteLines(markdown, lang) {
  const text = String(markdown ?? '').replace(/\r\n/g, '\n');
  const split = text.indexOf('<details>');
  let part = text;
  if (split >= 0) {
    part = lang === 'en'
      ? text.slice(0, split)
      : text.slice(split).replace(/<summary>[\s\S]*?<\/summary>/, '').replace(/<\/?details>/g, '');
  }
  return part.split('\n').map((l) => l.trim()).filter(Boolean).map((raw) => {
    let line = raw;
    let kind = 'p';
    if (/^#{1,6}\s/.test(line)) {
      kind = 'h';
      line = line.replace(/^#{1,6}\s+/, '');
    } else if (/^[-*]\s/.test(line)) {
      kind = 'li';
      line = line.replace(/^[-*]\s+/, '');
    }
    const parts = line.split(/(\*\*[^*]+\*\*)/).filter(Boolean).map((piece) => (
      piece.startsWith('**') && piece.endsWith('**')
        ? { text: piece.slice(2, -2), bold: true }
        : { text: piece.replace(/`/g, ''), bold: false }
    ));
    return { kind, parts };
  });
}

const STAGES = {
  downloading: 'Загрузка обновления',
  extracting: 'Распаковка файлов',
  done: 'Готово',
  error: 'Ошибка обновления',
};

/** A readable label for the updater's stage; an unknown stage is shown as it is. */
export const updateStageLabel = (stage) => STAGES[stage] ?? String(stage ?? '');
