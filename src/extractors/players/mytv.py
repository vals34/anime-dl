import re
import httpx
import logging
from typing import Optional
from core.base import VideoPlayer

logger = logging.getLogger(__name__)


class MyTVPlayer(VideoPlayer):
    @property
    def name(self) -> str:
        return "myTV"

    async def extract_direct_url(self, url: str, quality: str = "720") -> Optional[str]:
        """
        Extracts the direct video URL from a myTV/voembed URL.
        Supports quality selection (720, 1080, best).
        """
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

        try:
            async with httpx.AsyncClient(headers=headers, timeout=30) as client:
                response = await client.get(url)
                response.raise_for_status()
                html = response.text

                # Extract video sources from the page
                sources = self._extract_sources_from_html(html)
                
                if not sources:
                    logger.warning("Could not find video sources in myTV page.")
                    return None

                # Select the best source based on quality preference
                selected_url = self._select_source(sources, quality)
                
                if selected_url:
                    logger.debug(f"Selected myTV source: {selected_url[:100]}...")
                    return selected_url
                
                return None

        except Exception as e:
            logger.error(f"Error extracting myTV URL: {e}", exc_info=True)
            return None

    def _extract_sources_from_html(self, html: str) -> list:
        """Extract video sources from HTML."""
        sources = []
        
        # Pattern 1: Look for source variable
        source_match = re.search(r"var\s+source\s*=\s*'([^']+)'", html)
        if source_match:
            url = source_match.group(1)
            if '.m3u8' in url:
                sources.append({'file': url, 'type': 'hls', 'label': 'HLS'})
            elif '.mp4' in url:
                sources.append({'file': url, 'type': 'mp4', 'label': 'MP4'})
        
        # Pattern 2: Look for file in sources
        file_matches = re.findall(r'"file"\s*:\s*"([^"]+)"', html)
        for file_url in file_matches:
            if '.m3u8' in file_url:
                sources.append({'file': file_url, 'type': 'hls', 'label': 'HLS'})
            elif '.mp4' in file_url:
                label_match = re.search(rf'"{re.escape(file_url)}"[^}}]*"label"\s*:\s*"([^"]+)"', html)
                label = label_match.group(1) if label_match else 'MP4'
                sources.append({'file': file_url, 'type': 'mp4', 'label': label})
        
        # Pattern 3: Look for direct mp4 URLs in scripts
        mp4_matches = re.findall(r'(https?://[^"\']+\.mp4[^"\']*)', html)
        for mp4_url in mp4_matches:
            if mp4_url not in [s['file'] for s in sources]:
                sources.append({'file': mp4_url, 'type': 'mp4', 'label': 'MP4'})
        
        return sources

    def _select_source(self, sources: list, quality: str) -> Optional[str]:
        """Select the best source based on quality preference."""
        if not sources:
            return None
        
        # Priority: MP4 720p > MP4 1080p > MP4 other > HLS
        best_source = None
        best_priority = 999
        
        for source in sources:
            file_url = source.get('file', '')
            label = source.get('label', '')
            source_type = source.get('type', '')
            
            priority = 999
            
            if source_type == 'mp4' and quality in label:
                priority = 1
            elif source_type == 'mp4' and '1080' in label:
                priority = 2
            elif source_type == 'mp4':
                priority = 3
            elif quality in label:
                priority = 4
            elif '1080' in label:
                priority = 5
            elif source_type == 'hls' and 'm3u8' in file_url:
                priority = 6
            
            if priority < best_priority:
                best_priority = priority
                best_source = source
        
        return best_source.get('file') if best_source else None
