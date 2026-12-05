export type CheckStatus = 'ok' | 'warn' | 'fail';
export type CheckArea = 'service' | 'twitch' | 'steam' | 'giveaways' | 'network' | 'updates' | 'settings' | 'system';

export interface DiagnosticFix {
  id: string;
  label: string;
  confirm: string | null;
  client: boolean;
  uri: string | null;
  code: string | null;
  auto: boolean;
  elevated: boolean;
}

export type StepActionType = 'open_proxy_settings' | 'open_logs_folder' | 'open_disk_cleanup' | 'open_app_folder' | 'open_windows_security';
export interface StepAction { label: string; type: StepActionType }
export interface AutoFix { at: number | null; id: string; ok: boolean; message: string; done: string[] }

export interface FixResult {
  id: string;
  ok: boolean;
  message: string;
  restart: boolean;
  done: string[];
  steps: string[];
}

export interface FixPlan {
  confirm: string | null;
  messages: { type: string; [key: string]: unknown }[];
  copy: string | null;
}

export interface DiagnosticCheck {
  id: string;
  status: CheckStatus;
  area: CheckArea;
  title: string;
  detail: string;
  advice: string;
  action: 'close_other' | null;
  pid: number | null;
  fix: DiagnosticFix | null;
  steps: string[];
  stepActions: StepAction[];
}

export interface DiagnosticsResult {
  checks: DiagnosticCheck[];
  report: string;
  error: string | null;
  autoFixes: AutoFix[];
}

export function statusView(status: string): { icon: 'check' | 'alert' | 'cross'; tone: CheckStatus };
export function parseDiagnosticsMessage(data: unknown): DiagnosticsResult | null;
export const AREA_ORDER: readonly CheckArea[];
export function groupChecks(checks: DiagnosticCheck[]): { area: CheckArea; checks: DiagnosticCheck[] }[];
export function countProblems(checks: DiagnosticCheck[]): { fail: number; warn: number };
export function overallStatus(checks: DiagnosticCheck[]): CheckStatus;
export function hostAvailable(win: unknown): boolean;
export function planFix(fix: DiagnosticFix | null | undefined, busy: boolean): FixPlan | null;
export function parseFixResult(data: unknown): FixResult | null;
export function noticeFor(check: DiagnosticCheck, notice: FixResult | null): boolean;
export function noticeOrphan(checks: DiagnosticCheck[], notice: FixResult | null): boolean;
export function restartOffered(notice: FixResult | null): boolean;
export function controlsBusy(running: boolean, fixing: string | null): boolean;

export const STEP_ACTION_TYPES: readonly StepActionType[];
export function stepActionMessage(action: unknown): { type: 'STEP_ACTION'; action: StepActionType } | null;

export interface FixAllItem { id: string; label: string; confirm: string | null; elevated: boolean }
export interface FixAllPlan { items: FixAllItem[]; parts: string[]; confirm: string; queue: string[] }
export interface FixAllEntry { id: string; label: string; ok: boolean; restart: boolean; message: string; done: string[]; steps: string[] }
export interface FixAllState { queue: string[]; labels: Record<string, string>; results: FixAllEntry[]; cancelled: boolean }
export interface FixAllSummary {
  fixed: string[];
  pendingRestart: string[];
  needsRestart: boolean;
  failed: { label: string; message: string }[];
  leftSteps: { title: string; steps: string[] }[];
}
export function splitAutoFixes(fixes: AutoFix[]): { fixed: AutoFix[]; failed: AutoFix[] };
export function planFixAll(checks: DiagnosticCheck[], busy: boolean): FixAllPlan | null;
export function initFixAll(plan: FixAllPlan): FixAllState;
export function cancelFixAll(state: FixAllState): FixAllState;
export function nextFixAllStep(state: FixAllState, fixResult: FixResult | null): { state: FixAllState; next: string | null; done: boolean; ignored: boolean };
export function fixAllSummary(results: FixAllEntry[], finalChecks: DiagnosticCheck[]): FixAllSummary;
