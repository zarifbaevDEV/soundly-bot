"""Music search service — finds tracks on YouTube by artist/title query."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import List, Optional

from bot.services.youtube_downloader import YouTubeTrack, youtube_downloader

logger = logging.getLogger(__name__)


@dataclass
class MusicSearchResult:
    """Result containing found music tracks."""
    success: bool = False
    query: str = ""
    artist: str = ""
    title: str = ""
    tracks: List[YouTubeTrack] = field(default_factory=list)
    error: Optional[str] = None


class MusicSearch:
    """Searches for music tracks on YouTube."""

    async def search_by_name(self, query: str, max_results: int = 5) -> MusicSearchResult:
        """
        Search for tracks by name/query.

        Args:
            query: Song name, artist, or any search text.
            max_results: Maximum number of results.

        Returns:
            MusicSearchResult with found tracks.
        """
        result = MusicSearchResult(query=query)

        tracks = await youtube_downloader.search_tracks(query, max_results=max_results)

        if not tracks:
            result.error = "No tracks found."
            return result

        result.success = True
        result.tracks = tracks

        # Use first result as the "main" match
        if tracks:
            result.artist = tracks[0].artist
            result.title = tracks[0].title

        return result

    async def search_by_recognition(self, artist: str, title: str) -> MusicSearchResult:
        """
        Search for tracks after Shazam recognition.

        Searches for the original song and variations.
        """
        query = f"{artist} - {title}"
        return await self.search_by_name(query)


music_search = MusicSearch()
