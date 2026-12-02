/** Why the shelf catalog may be empty or thin, and which sign-in fixes it. The catalog is built from the user's own
 * Twitch data: empty before the first sign-in; a TV (device-code) login gets no campaign list from Twitch, only the
 * campaigns the app finds through live channels and the started ones. */
export type CatalogHint = 'sign_in' | 'tv_login' | null;

export interface CatalogHintInput {
  stateLoaded: boolean; // the service's state has arrived: before it, user_id is '' even for a signed-in user
  signedIn: boolean;
  authClient?: 'android' | 'tv' | null;
  gamesCount: number;
  codePending: boolean; // a device code is shown on the dashboard: the sign-in is already under way
}

export function catalogHint({ stateLoaded, signedIn, authClient, gamesCount, codePending }: CatalogHintInput): CatalogHint {
  if (!stateLoaded) return null;
  if (signedIn && authClient === 'tv') return 'tv_login';
  if (!signedIn && gamesCount === 0 && !codePending) return 'sign_in';
  return null;
}
