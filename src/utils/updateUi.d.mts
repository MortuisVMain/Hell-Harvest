export interface ReleaseNoteLine {
  kind: 'h' | 'li' | 'p';
  parts: { text: string; bold: boolean }[];
}
export function releaseNoteLines(markdown: string | null | undefined, lang: 'ru' | 'en'): ReleaseNoteLine[];
export function updateStageLabel(stage: string | null | undefined): string;
