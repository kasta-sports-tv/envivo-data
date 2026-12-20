#!/usr/bin/env python3
"""Collect stream links and match metadata into matches.json."""
from __future__ import annotations

import json
import logging
import re
import sys
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "matches.json"

ENVIVO_CATALOG = "https://envivo.evaulthub.com/api/catalog"
ENVIVO_PLAY = "https://envivo.evaulthub.com/api/channels/{channel_id}/play"
WATCH_API = "https://api.embdlol.st/watch"
PPV_API = "http://api.ppv.st/api/streams"
MATCHORA_URLS = {
    "schedule": "https://matchora.pro/api/v1/schedule",
    "live": "https://matchora.pro/api/v1/live",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SportsDataCollector/1.0)",
    "Accept": "application/json, text/plain, */*",
}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
TIMEOUT = 25

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


def get_json(url: str) -> Any:
    response = SESSION.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def post_json(url: str, payload: dict[str, Any]) -> Any:
    response = SESSION.post(url, json=payload, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def walk(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def first(item: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = item.get(key)
        if value not in (None, ""):
            return value
    return None


def as_text(value: Any) -> str:
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    return ""


def normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKD", as_text(value)).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"\b(fc|cf|afc|fk|sc|ac|club|the)\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def team_pair(item: dict[str, Any]) -> tuple[str, str]:
    home = first(item, "homeTeam", "home_team", "home", "team1", "participant1", "competitor1")
    away = first(item, "awayTeam", "away_team", "away", "team2", "participant2", "competitor2")
    if isinstance(home, dict):
        home = first(home, "name", "title", "shortName")
    if isinstance(away, dict):
        away = first(away, "name", "title", "shortName")
    return as_text(home), as_text(away)


def event_title(item: dict[str, Any]) -> str:
    return as_text(first(item, "name", "title", "event", "matchName", "match_name", "label"))


def is_event(item: dict[str, Any]) -> bool:
    home, away = team_pair(item)
    title = event_title(item)
    return bool((home and away) or (title and any(x in title.lower() for x in (" at ", " vs. ", " vs ", " v. ", " v "))))


def flatten_events(payload: Any) -> list[dict[str, Any]]:
    found = []
    seen = set()
    for item in walk(payload):
        if is_event(item):
            marker = str(first(item, "id", "eventId", "matchId")) + "|" + event_title(item)
            if marker not in seen:
                seen.add(marker)
                found.append(item)
    return found


def event_teams(item: dict[str, Any]) -> tuple[str, str]:
    home, away = team_pair(item)
    if home and away:
        return home, away
    title = event_title(item)
    for sep in (" at ", " vs. ", " vs ", " v. ", " v ", " - "):
        parts = re.split(re.escape(sep), title, maxsplit=1, flags=re.I)
        if len(parts) == 2 and all(x.strip() for x in parts):
            return parts[0].strip(), parts[1].strip()
    return "", ""


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    seq = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    overlap = len(ta & tb) / max(1, len(ta | tb))
    if na in nb or nb in na:
        seq = max(seq, 0.88)
    return max(seq, overlap)


def match_score(a: dict[str, Any], b: dict[str, Any]) -> float:
    ah, aa = event_teams(a)
    bh, ba = event_teams(b)
    if not all((ah, aa, bh, ba)):
        return similarity(event_title(a), event_title(b)) * 0.75
    direct = (similarity(ah, bh) + similarity(aa, ba)) / 2
    reverse = (similarity(ah, ba) + similarity(aa, bh)) / 2
    return max(direct, reverse)


def nested_value(value: Any, keys: tuple[str, ...], depth: int = 0) -> Any:
    if depth > 5:
        return None
    if isinstance(value, dict):
        for key in keys:
            found = value.get(key)
            if isinstance(found, (str, int, float)) and str(found).strip():
                return found
        for child in value.values():
            found = nested_value(child, keys, depth + 1)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = nested_value(child, keys, depth + 1)
            if found:
                return found
    return None


def team_logo(item: dict[str, Any], side: str) -> Any:
    direct_keys = (
        ("home_badge", "homeBadge", "homeTeamImage", "homeTeamLogo", "homeLogo", "home_logo",
         "homeTeamImageUrl", "homeTeamLogoUrl", "home_logo_url")
        if side == "home" else
        ("away_badge", "awayBadge", "awayTeamImage", "awayTeamLogo", "awayLogo", "away_logo",
         "awayTeamImageUrl", "awayTeamLogoUrl", "away_logo_url")
    )
    value = first(item, *direct_keys)
    if value:
        return value
    side_obj = first(item, "homeTeam", "home_team", "home") if side == "home" else first(item, "awayTeam", "away_team", "away")
    if isinstance(side_obj, dict):
        value = nested_value(side_obj, ("logo", "image", "badge", "crest", "imageUrl", "image_url", "logoUrl", "logo_url", "url"))
        if value:
            return value
    return None


def league_logo(item: dict[str, Any]) -> Any:
    value = first(item, "leagueLogo", "league_logo", "competitionLogo",
                  "competition_logo", "tournamentLogo", "tournament_logo",
                  "league_badge", "leagueBadge", "leagueImage", "competitionImage", "tournamentImage")
    if value:
        return value
    for key in ("league", "competition", "tournament"):
        obj = item.get(key)
        if isinstance(obj, dict):
            value = nested_value(obj, ("logo", "image", "badge", "icon", "imageUrl", "image_url", "logoUrl", "logo_url", "url"))
            if value:
                return value
    return None


def event_timestamp(item: dict[str, Any]) -> float | None:
    value = first(item, "date", "starts_at", "startTime", "start_time",
                  "kickoff", "timestamp", "startDate", "start_date")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            number = float(value)
            return number
        except ValueError:
            pass
    return None


def sport_group(item: dict[str, Any]) -> str:
    raw = as_text(first(item, "sport", "sportName", "category", "category_name",
                        "tag", "league", "leagueName")).lower()
    if any(x in raw for x in ("basket", "nba", "wnba")):
        return "basketball"
    if any(x in raw for x in ("soccer", "football", "fifa", "uefa", "liga", "serie", "premier")) and "american" not in raw and "nfl" not in raw:
        return "soccer"
    if any(x in raw for x in ("american football", "nfl", "ncaa football")):
        return "american_football"
    if any(x in raw for x in ("tennis", "atp", "wta")):
        return "tennis"
    if any(x in raw for x in ("hockey", "nhl")):
        return "hockey"
    return ""


def ppv_match_score(match: dict[str, Any], candidate: dict[str, Any]) -> float:
    score = match_score(match, candidate)
    if score <= 0:
        return score

    match_sport = sport_group(match)
    ppv_sport = sport_group(candidate)
    if match_sport and ppv_sport and match_sport != ppv_sport:
        return 0.0

    match_time = event_timestamp(match)
    ppv_time = event_timestamp(candidate)
    if match_time is not None and ppv_time is not None:
        delta_hours = abs(match_time - ppv_time) / 3600
        if delta_hours > 36:
            return 0.0
        if delta_hours <= 6:
            score += 0.04
        elif delta_hours <= 18:
            score += 0.02

    return min(score, 1.0)


def is_finished(item: dict[str, Any]) -> bool:
    status = as_text(first(item, "status", "state", "shortStatus", "short_status")).strip().upper()
    finished = {
        "FT", "AET", "PEN", "AP", "FINAL", "FINISHED", "ENDED",
        "COMPLETED", "FULL_TIME", "FULLTIME", "POST", "CANCELLED",
        "CANCELED", "ABANDONED", "AWARDED", "WO"
    }
    if status in finished:
        return True
    # Matchora's schedule/live feeds are authoritative; do not infer completion
    # from kickoff time alone because delayed and in-progress events can be past-dated.
    return False


def find_m3u8(value: Any) -> str | None:
    if isinstance(value, dict):
        for child in value.values():
            found = find_m3u8(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_m3u8(child)
            if found:
                return found
    elif isinstance(value, str) and ".m3u8" in value:
        return value
    return None


def fetch_envivo_streams(catalog: Any) -> list[dict[str, Any]]:
    channels = []
    for item in walk(catalog):
        channel_id = first(item, "id", "channelId", "channel_id")
        if channel_id is None:
            continue
        if not any(k in item for k in ("name", "title", "homeTeam", "awayTeam", "event")):
            continue
        if item not in channels:
            channels.append(item)

    results = []
    for channel in channels:
        channel_id = first(channel, "id", "channelId", "channel_id")
        try:
            play = get_json(ENVIVO_PLAY.format(channel_id=channel_id))
            watch_id = next((first(x, "watchId", "watch_id") for x in walk(play)
                             if first(x, "watchId", "watch_id")), None)
            stream_url = None
            if watch_id:
                watch = post_json(WATCH_API, {"watchId": watch_id})
                for obj in walk(watch):
                    for key in ("url", "src", "hls", "m3u8", "playlist", "streamUrl"):
                        value = obj.get(key)
                        if isinstance(value, str) and ".m3u8" in value:
                            stream_url = value
                            break
                    if stream_url:
                        break
                if not stream_url:
                    stream_url = find_m3u8(watch)
            if stream_url:
                merged = dict(channel)
                merged["stream_url"] = stream_url
                merged["channel_id"] = channel_id
                results.append(merged)
            else:
                logging.warning("No HLS URL returned for Envivo channel %s", channel_id)
        except Exception as exc:
            logging.warning("Envivo channel %s failed: %s", channel_id, exc)
        time.sleep(0.15)
    return results


def collect() -> dict[str, Any]:
    logging.info("Downloading source data...")
    catalog = get_json(ENVIVO_CATALOG)
    ppv = get_json(PPV_API)
    matchora = {}
    for name, url in MATCHORA_URLS.items():
        try:
            matchora[name] = get_json(url)
            logging.info("Matchora %s loaded", name)
        except Exception as exc:
            logging.warning("Matchora %s unavailable: %s", name, exc)

    envivo_events = fetch_envivo_streams(catalog)
    ppv_events = flatten_events(ppv)
    # Only the current schedule and live feeds are authoritative for inclusion.
    # The scores feed may contain completed historical games, so it is deliberately
    # not used to populate this stream list.
    matchora_events = []
    for payload in matchora.values():
        matchora_events.extend(
            item for item in flatten_events(payload) if not is_finished(item)
        )

    unique_matchora = {}
    for item in matchora_events:
        key = str(first(item, "id", "matchId", "eventId") or event_title(item))
        unique_matchora[key] = item
    matchora_events = list(unique_matchora.values())

    output = []
    used_streams = set()
    for stream in envivo_events:
        best_match = None
        best_score = 0.0
        for candidate in matchora_events:
            score = match_score(stream, candidate)
            if score > best_score:
                best_score, best_match = score, candidate

        if not best_match or best_score < 0.68:
            logging.warning("Skipping unmatched Envivo stream: %s (score %.2f)",
                            event_title(stream), best_score)
            continue

        stream_url = stream.get("stream_url")
        if not stream_url or stream_url in used_streams:
            continue
        used_streams.add(stream_url)

        ppv_best = None
        ppv_score = 0.0
        for candidate in ppv_events:
            score = ppv_match_score(best_match, candidate)
            if score > ppv_score:
                ppv_score, ppv_best = score, candidate

        home, away = event_teams(best_match)
        item = {
            "id": first(best_match, "id", "matchId", "eventId") or first(stream, "id", "channel_id"),
            "homeTeam": home,
            "awayTeam": away,
            "streamUrl": stream_url,
            "streamType": "kwp1",
            "poster": first(ppv_best, "poster", "thumbnail", "image") if ppv_best and ppv_score >= 0.78 else None,
            "homeLogo": team_logo(best_match, "home"),
            "awayLogo": team_logo(best_match, "away"),
            "leagueLogo": league_logo(best_match),
            "sport": first(best_match, "sport", "sportName", "category"),
            "league": first(best_match, "league", "leagueName", "competition", "tournament"),
            "date": first(best_match, "date", "starts_at", "startTime", "start_time", "kickoff"),
            "status": first(best_match, "status", "state"),
            "score": first(best_match, "score", "scores"),
            "matchoraId": first(best_match, "id", "matchId", "eventId"),
            "envivoChannelId": first(stream, "channel_id"),
            "ppvMatchId": first(ppv_best, "id", "eventId") if ppv_best and ppv_score >= 0.72 else None,
        }
        output.append({k: v for k, v in item.items() if v is not None})

    result = {
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "timezone": "Europe/Kyiv",
        "count": len(output),
        "matches": output,
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logging.info("Saved %d matched streams to %s", len(output), OUTPUT)
    return result


if __name__ == "__main__":
    try:
        collect()
    except Exception as exc:
        logging.exception("Data update failed: %s", exc)
        sys.exit(1)
