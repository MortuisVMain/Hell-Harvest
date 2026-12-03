import json
import logging
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from atomic_json import atomic_write_json

logger = logging.getLogger("TwitchDropsSentinel.CampaignsFetcher")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
CACHE_FILE = DATA_DIR / "active_campaigns_cache.json"
INSTALLED_GAMES_FILE = DATA_DIR / "installed_games.json"
BOX_ART_CACHE_FILE = DATA_DIR / "box_art_cache.json"

from utils import smart_game_match, clean_title
from translate import _

def is_campaign_active_now(c: dict[str, Any], now_dt: datetime | None = None) -> bool:
    """
    Checks if a Twitch drop campaign is genuinely active right now:
    - Status is not EXPIRED
    - End date is in the future (endAt > now)
    - Start date has begun (startAt <= now)
    - Has at least one valid, unexpired reward
    """
    if not isinstance(c, dict):
        return False

    if now_dt is None:
        now_dt = datetime.now(timezone.utc)

    status = str(c.get("status", "")).upper()
    if status == "EXPIRED":
        return False

    # Check endAt
    end_at_str = c.get("endAt")
    if end_at_str:
        try:
            end_dt = datetime.fromisoformat(str(end_at_str).replace("Z", "+00:00"))
            if end_dt <= now_dt:
                return False
        except (ValueError, TypeError) as exc:
            logger.debug("Failed to parse campaign endAt '%s': %s", end_at_str, exc)

    # Check startAt
    start_at_str = c.get("startAt")
    if start_at_str:
        try:
            start_dt = datetime.fromisoformat(str(start_at_str).replace("Z", "+00:00"))
            if start_dt > now_dt:
                return False
        except (ValueError, TypeError) as exc:
            logger.debug("Failed to parse campaign startAt '%s': %s", start_at_str, exc)

    # Check rewards if present
    rewards = c.get("rewards")
    if rewards and isinstance(rewards, list) and len(rewards) > 0:
        has_valid_reward = False
        for r in rewards:
            if not isinstance(r, dict):
                continue
            r_status = str(r.get("status", "")).upper()
            if r_status == "EXPIRED":
                continue
            r_end = r.get("endAt")
            if r_end:
                try:
                    r_end_dt = datetime.fromisoformat(str(r_end).replace("Z", "+00:00"))
                    if r_end_dt <= now_dt:
                        continue
                except (ValueError, TypeError) as exc:
                    logger.debug("Failed to parse reward endAt '%s': %s", r_end, exc)
            has_valid_reward = True
            break
        if not has_valid_reward:
            return False

    return True

class CampaignsFetcher:
    def __init__(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._cached_campaigns: list[dict[str, Any]] = []
        self._cached_catalog: list[dict[str, Any]] = []
        self._last_fetch_time: float = 0
        self._source: str = "none"  # "twitch" (the app's own Twitch data) or "none"
        self._installed_games: list[dict[str, Any]] = self._load_installed_games()
        self._box_art_cache: dict[str, str] = self._load_box_art_cache()
        self._load_cache()

    def _load_box_art_cache(self) -> dict[str, str]:
        if BOX_ART_CACHE_FILE.exists():
            try:
                with open(BOX_ART_CACHE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        return data
            except Exception as e:
                logger.error(f"Failed to load box_art_cache.json: {e}")
        return {}

    def _save_box_art_cache(self) -> None:
        try:
            with open(BOX_ART_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(self._box_art_cache, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Failed to save box_art_cache: {e}")

    def _load_installed_games(self) -> list[dict[str, Any]]:
        if INSTALLED_GAMES_FILE.exists():
            try:
                with open(INSTALLED_GAMES_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"Failed to load installed_games.json: {e}")
        return []

    def _load_cache(self) -> None:
        if CACHE_FILE.exists():
            try:
                with open(CACHE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    campaigns = data.get("campaigns") if isinstance(data, dict) and data.get("source") == "twitch" else None
                    if isinstance(campaigns, list):
                        self._cached_campaigns = campaigns
                        self._source = "twitch"
                        self._last_fetch_time = CACHE_FILE.stat().st_mtime
                        self._build_catalog()
                        logger.info(f"Loaded {len(campaigns)} campaigns from local cache (twitch).")
                    else:
                        logger.info("Ignoring a campaigns cache without Twitch source marker; the catalog stays empty until the first Twitch fetch.")
            except Exception as e:
                logger.error(f"Failed to read campaigns cache: {e}")

    @property
    def catalog_source(self) -> str:
        return self._source if self._cached_campaigns else "none"

    @property
    def catalog_updated_at(self) -> float | None:
        """Epoch seconds of the last catalog built from Twitch data (or of the cache it was loaded from); None before any."""
        return self._last_fetch_time or None

    def mark_checked(self) -> None:
        """Twitch data was re-read and is unchanged: only the freshness time moves."""
        if self._cached_campaigns:
            self._last_fetch_time = time.time()

    def set_first_party(self, campaigns: list[dict[str, Any]]) -> bool:
        """Take the per-game campaigns built from Twitch's own data as the catalog source (see twitch_catalog)."""
        if not campaigns:
            logger.warning("First-party campaigns list is empty; keeping the current catalog source (%s).", self.catalog_source)
            return False
        self._cached_campaigns = campaigns
        self._source = "twitch"
        self._last_fetch_time = time.time()
        try:
            atomic_write_json(CACHE_FILE, {"source": "twitch", "saved_at": self._last_fetch_time, "campaigns": campaigns})
        except Exception as e:
            logger.error("Failed to save first-party campaigns cache: %s", e, exc_info=True)
        self._build_catalog()
        logger.info("Catalog now comes from Twitch data: %d games.", len(campaigns))
        return True

    def sync_active_drops(self, rebuild: bool = True) -> dict[str, Any]:
        """Rebuilds the catalog from the current Twitch-sourced campaigns (unless the caller just did) and returns metrics on active drops."""
        campaigns = self._cached_campaigns
        if rebuild:
            self._build_catalog()
        active_count = len([g for g in self._cached_catalog if g.get("has_drops")])
        logger.info(_("sentinel", "sync_complete").format(active=active_count, total=len(self._cached_catalog)))
        return {
            "active_drops_count": active_count,
            "total_campaigns": len(campaigns),
            "total_catalog": len(self._cached_catalog),
        }

    def _build_catalog(self) -> None:
        """
        Merge user's installed games with live Twitch campaigns to form the
        authentic all_catalog_games dataset. Only genuinely active campaigns
        get has_drops=True.
        """
        now_dt = datetime.now(timezone.utc)

        # Map cleaned titles to campaign objects
        campaign_map: dict[str, dict[str, Any]] = {}
        exact_campaign_map: dict[str, dict[str, Any]] = {}
        for c in self._cached_campaigns:
            gname = c.get("gameDisplayName")
            if not gname:
                continue
            norm_name = clean_title(gname)
            campaign_map[norm_name] = c
            exact_campaign_map[gname.strip().lower()] = c

        catalog: list[dict[str, Any]] = []
        matched_campaign_keys: set[str] = set()

        # 1. Process installed games
        for ig in self._installed_games:
            name = ig.get("name", "").strip()
            norm = clean_title(name)
            exact_norm = name.lower()

            matched_c = exact_campaign_map.get(exact_norm) or campaign_map.get(norm)
            matched_key = None
            is_active = matched_c is not None and is_campaign_active_now(matched_c, now_dt)

            if is_active and matched_c:
                matched_key = matched_c.get("gameDisplayName", "").strip().lower()
                matched_campaign_keys.add(matched_key)
                matched_campaign_keys.add(clean_title(matched_key))
                
                box_art = matched_c.get("gameBoxArtURL") or ig.get("box_art")
                if box_art and "120x160" in box_art:
                    box_art = box_art.replace("120x160", "285x380")

                catalog.append({
                    "id": ig.get("id") or str(matched_c.get("gameId")),
                    "name": name,
                    "is_installed": True,
                    "has_drops": True,
                    "is_active_now": True,
                    "category": ig.get("category") or "Установлено / Drops",
                    "box_art": box_art,
                    "drops_start_at": matched_c.get("startAt"),
                    "drops_end_at": matched_c.get("endAt"),
                    "rewards_count": len(matched_c.get("rewards", [])),
                    "is_account_connected": matched_c.get("isAccountConnected", True),
                    "account_link_url": matched_c.get("accountLinkURL") or "https://www.twitch.tv/settings/connections",
                })
            else:
                catalog.append({
                    "id": ig.get("id"),
                    "name": name,
                    "is_installed": True,
                    "has_drops": False,
                    "is_active_now": False,
                    "category": ig.get("category") or "Установлено",
                    "box_art": ig.get("box_art"),
                })

        # 2. Add remaining active Twitch Drop games (not installed locally)
        for c in self._cached_campaigns:
            if not is_campaign_active_now(c, now_dt):
                continue
            gname = c.get("gameDisplayName")
            if not gname:
                continue
            norm_exact = gname.strip().lower()
            norm_clean = clean_title(gname)

            if norm_exact in matched_campaign_keys or norm_clean in matched_campaign_keys:
                continue
            
            matched_campaign_keys.add(norm_exact)
            matched_campaign_keys.add(norm_clean)

            gid = str(c.get("gameId") or norm_clean.replace(" ", "-"))
            box_art = c.get("gameBoxArtURL")
            if box_art and "120x160" in box_art:
                box_art = box_art.replace("120x160", "285x380")

            catalog.append({
                "id": f"twitch-{gid}",
                "name": gname,
                "is_installed": False,
                "has_drops": True,
                "is_active_now": True,
                "category": "Twitch Drops",
                "box_art": box_art,
                "drops_start_at": c.get("startAt"),
                "drops_end_at": c.get("endAt"),
                "rewards_count": len(c.get("rewards", [])),
                "is_account_connected": c.get("isAccountConnected", True),
                "account_link_url": c.get("accountLinkURL") or "https://www.twitch.tv/settings/connections",
            })

        # Sort: Active drops on installed games first, then all other active drops, then remaining installed games
        def sort_key(item: dict[str, Any]) -> tuple[int, str]:
            has_drops = item.get("has_drops", False)
            is_installed = item.get("is_installed", False)
            if has_drops and is_installed:
                priority_rank = 0
            elif has_drops:
                priority_rank = 1
            elif is_installed:
                priority_rank = 2
            else:
                priority_rank = 3
            return (priority_rank, item.get("name", "").lower())

        catalog.sort(key=sort_key)
        self._cached_catalog = catalog
        logger.info(_("sentinel", "catalog_built").format(games=len(catalog), active=sum(1 for g in catalog if g.get('has_drops'))))

    def find_active_campaign(self, query: str) -> dict[str, Any] | None:
        """Find active Twitch drop campaign matching a query string."""
        q_raw = query.strip().lower()
        q_clean = clean_title(query)
        if not q_clean:
            return None

        now_dt = datetime.now(timezone.utc)

        # 1. Exact match
        for c in self._cached_campaigns:
            gname = c.get("gameDisplayName", "")
            if gname.strip().lower() == q_raw and is_campaign_active_now(c, now_dt):
                return c

        # 2. Smart match (with version guard & subtitle support)
        for c in self._cached_campaigns:
            gname = c.get("gameDisplayName", "")
            if smart_game_match(gname, query) and is_campaign_active_now(c, now_dt):
                return c

        return None

    def verify_game(self, query: str) -> dict[str, Any]:
        """
        3-Tier verification of a game for guaranteed drops:
        Tier 1: Active drops on Twitch right now (Guaranteed rewards).
        Tier 2: Installed PC game with or without drops.
        Tier 3: Unverified / Custom entry.
        """
        q_raw = query.strip()
        if not q_raw:
            return {
                "verified": False,
                "status": "EMPTY",
                "message": "Введите название игры",
            }

        matched_campaign = self.find_active_campaign(q_raw)
        if matched_campaign:
            box_art = matched_campaign.get("gameBoxArtURL") or ""
            if "120x160" in box_art:
                box_art = box_art.replace("120x160", "285x380")

            rewards = matched_campaign.get("rewards") or []
            rewards_summary = []
            for r in rewards[:6]:
                tb = r.get("timeBasedDrops") or []
                d_name = tb[0].get("name") if tb else r.get("name")
                req_min = tb[0].get("requiredMinutesWatched", 0) if tb else 0
                rewards_summary.append({
                    "id": r.get("id"),
                    "name": d_name or r.get("name"),
                    "minutes": req_min,
                })

            end_at = matched_campaign.get("endAt")
            return {
                "verified": True,
                "status": "ACTIVE_DROPS_NOW",
                "canonical_name": matched_campaign.get("gameDisplayName"),
                "game_id": str(matched_campaign.get("gameId")),
                "box_art": box_art,
                "has_active_drops": True,
                "drops_end_at": end_at,
                "rewards_count": len(rewards),
                "rewards": rewards_summary,
                "message": f"Кампания АКТИВНА на Twitch! Доступно {len(rewards)} наград.",
            }

        # Check installed games
        q_clean = clean_title(q_raw)
        for ig in self._installed_games:
            ig_name = ig.get("name", "")
            if clean_title(ig_name) == q_clean or q_clean in clean_title(ig_name):
                return {
                    "verified": True,
                    "status": "NO_ACTIVE_DROPS",
                    "canonical_name": ig_name,
                    "game_id": str(ig.get("id", "")),
                    "box_art": ig.get("box_art"),
                    "has_active_drops": False,
                    "is_installed": True,
                    "message": "Игра установлена на ПК, но на Twitch прямо сейчас нет активных Drops. Hell Harvest встанет в очередь авто-ожидания.",
                }

        # Not found in active drops
        return {
            "verified": False,
            "status": "NO_ACTIVE_DROPS",
            "canonical_name": q_raw,
            "has_active_drops": False,
            "is_installed": False,
            "message": "На Twitch прямо сейчас нет активных кампаний Drops для этой игры. При добавлении Hell Harvest будет ожидать старта официальной раздачи.",
        }

    def search_games(self, query: str) -> list[dict[str, Any]]:
        """
        Unified multi-source game search:
        1. Live Twitch Drops campaigns (Guaranteed active rewards & canonical IGDB name)
        2. Installed PC games (Local games with or without drops)
        3. Steam Store Search API (Canonical English titles & 600x900 library posters)
        """
        q = query.strip()
        if not q or len(q) < 2:
            return []

        q_clean = clean_title(q)
        results: list[dict[str, Any]] = []
        seen_names = set()

        # 1. Match from cached live Twitch drop campaigns
        for c in self._cached_campaigns:
            gname = c.get("gameDisplayName") or ""
            if not gname:
                continue
            if q_clean in clean_title(gname) or smart_game_match(gname, q):
                norm_key = gname.lower()
                if norm_key not in seen_names:
                    seen_names.add(norm_key)
                    box_art = c.get("gameBoxArtURL") or ""
                    if "120x160" in box_art:
                        box_art = box_art.replace("120x160", "285x380")
                    rewards = c.get("rewards") or []
                    results.append({
                        "name": gname,
                        "canonical_name": gname,
                        "box_art": box_art or self._box_art_cache.get(norm_key),
                        "has_active_drops": True,
                        "is_installed": any(clean_title(ig.get("name", "")) == clean_title(gname) for ig in self._installed_games),
                        "status": "ACTIVE_DROPS",
                        "drops_end_at": c.get("endAt"),
                        "rewards_count": len(rewards),
                    })

        # 2. Match from installed PC games
        for ig in self._installed_games:
            ign = ig.get("name", "")
            if not ign:
                continue
            if q_clean in clean_title(ign):
                norm_key = ign.lower()
                if norm_key not in seen_names:
                    seen_names.add(norm_key)
                    results.append({
                        "name": ign,
                        "canonical_name": ign,
                        "box_art": ig.get("box_art") or self._box_art_cache.get(norm_key),
                        "has_active_drops": False,
                        "is_installed": True,
                        "status": "INSTALLED",
                        "drops_end_at": None,
                        "rewards_count": 0,
                    })

        # 3. Query Steam Store Search API (Canonical English titles & 600x900 posters)
        try:
            steam_url = f"https://store.steampowered.com/api/storesearch/?term={urllib.parse.quote(q)}&l=english&cc=US"
            req = urllib.request.Request(
                steam_url,
                headers={"User-Agent": "TwitchDropsSentinel/3.0", "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=3.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                items = data.get("items", [])
                has_new_cache = False
                for item in items[:6]:
                    app_id = item.get("id")
                    s_name = item.get("name")
                    if not app_id or not s_name:
                        continue
                    norm_key = s_name.lower()
                    poster = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{app_id}/library_600x900.jpg"
                    if self._box_art_cache.get(norm_key) != poster:
                        self._box_art_cache[norm_key] = poster
                        has_new_cache = True

                    if norm_key not in seen_names:
                        seen_names.add(norm_key)
                        results.append({
                            "name": s_name,
                            "canonical_name": s_name,
                            "box_art": poster,
                            "has_active_drops": False,
                            "is_installed": any(clean_title(ig.get("name", "")) == clean_title(s_name) for ig in self._installed_games),
                            "status": "STEAM",
                            "drops_end_at": None,
                            "rewards_count": 0,
                        })
                if has_new_cache:
                    self._save_box_art_cache()
        except Exception as e:
            logger.debug(f"Steam store search failed: {e}")

        return results[:10]

    def refresh_installed_games(self, scanned_games: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Reloads installed_games.json (or takes fresh list) and rebuilds the merged catalog."""
        if scanned_games is not None:
            self._installed_games = [dict(g) for g in scanned_games]
        else:
            self._installed_games = self._load_installed_games()
        self._build_catalog()
        logger.info(_("sentinel", "fetcher_refreshed").format(installed=len(self._installed_games), catalog=len(self._cached_catalog)))
        return self._installed_games

    def get_catalog(self) -> list[dict[str, Any]]:
        if not self._cached_catalog:
            self._build_catalog()
        return self._cached_catalog

    def get_installed_game_names(self) -> list[str]:
        return [g["name"] for g in self.get_catalog() if g.get("is_installed")]

    def get_raw_campaigns(self) -> list[dict[str, Any]]:
        return self._cached_campaigns

CAMPAIGNS_FETCHER = CampaignsFetcher()

