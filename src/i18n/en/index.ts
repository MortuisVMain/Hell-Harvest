import { APP } from './app';
import { DASHBOARD } from './dashboard';
import { DIAGNOSTICS } from './diagnostics';
import { DIMMER } from './dimmer';
import { GIVEAWAYS } from './giveaways';
import { SETTINGS } from './settings';
import { SHELF } from './shelf';
import { STATE } from './state';
import { STEAM_IDLE } from './steamIdle';
import { TRAY } from './tray';

export const EN: Record<string, string> = {
  ...APP,
  ...DASHBOARD,
  ...DIAGNOSTICS,
  ...DIMMER,
  ...GIVEAWAYS,
  ...SETTINGS,
  ...SHELF,
  ...STATE,
  ...STEAM_IDLE,
  ...TRAY,
};
