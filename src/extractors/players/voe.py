import re
import httpx
import logging
import requests
import websocket
import json
import time
from typing import Optional, Tuple
from core.base import VideoPlayer

logger = logging.getLogger(__name__)


class VoePlayer(VideoPlayer):
    @property
    def name(self) -> str:
        return "VOE"

    async def extract_direct_url(self, url: str, quality: str = "720") -> Optional[str]:
        """
        Extracts the direct video URL from a VOE URL.
        Supports quality selection (720, 1080, best).
        Uses CDP to connect to existing browser if available.
        """
        # Try CDP first (faster and more reliable)
        cdp_url = await self._extract_via_cdp(url, quality)
        if cdp_url:
            return cdp_url
        
        # Fallback to HTTP parsing
        return await self._extract_via_http(url, quality)

    async def _extract_via_cdp(self, url: str, quality: str) -> Optional[str]:
        """Extract URL using Chrome DevTools Protocol."""
        try:
            # Connect to existing Chrome instance
            resp = requests.get('http://127.0.0.1:9600/json', timeout=2)
            targets = resp.json()
            
            page_ws = None
            for target in targets:
                if target.get('type') == 'page':
                    page_ws = target.get('webSocketDebuggerUrl')
                    break
            
            if not page_ws:
                return None
            
            ws = websocket.create_connection(page_ws, timeout=10)
            msg_id = 1
            logger.debug(f"CDP connected to {page_ws}")
            
            # Navigate to URL
            ws.send(json.dumps({'id': msg_id, 'method': 'Page.enable'}))
            msg_id += 1
            ws.send(json.dumps({'id': msg_id, 'method': 'Page.navigate', 'params': {'url': url}}))
            msg_id += 1
            
            # Wait for page load
            time.sleep(5)
            
            # Extract JWPlayer config
            ws.send(json.dumps({
                'id': msg_id,
                'method': 'Runtime.evaluate',
                'params': {
                    'expression': '''
                        (() => {
                            if (typeof jwplayer !== 'undefined') {
                                try {
                                    const player = jwplayer(0) || jwplayer();
                                    const cfg = player.getConfig();
                                    if (cfg && cfg.playlist && cfg.playlist[0]) {
                                        const playlist = cfg.playlist[0];
                                        const sources = playlist.allSources || playlist.sources || [];
                                        return JSON.stringify(sources.map(s => ({
                                            file: s.file,
                                            type: s.type,
                                            label: s.label
                                        })));
                                    }
                                } catch(e) {}
                            }
                            return null;
                        })()
                    ''',
                    'returnByValue': True
                }
            }))
            
            # Wait for response
            while True:
                resp = json.loads(ws.recv())
                if resp.get('id') == msg_id:
                    result = resp.get('result', {}).get('result', {}).get('value')
                    ws.close()
                    
                    logger.debug(f"CDP evaluation result: {result[:200] if result else None}")
                    
                    if result:
                        sources = json.loads(result)
                        return self._select_source(sources, quality)
                    break
            
            ws.close()
            return None
            
        except Exception as e:
            logger.debug(f"CDP extraction failed: {type(e).__name__}: {e}")
            return None

    async def _extract_via_http(self, url: str, quality: str) -> Optional[str]:
        """Extract URL using HTTP requests (fallback)."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

        try:
            async with httpx.AsyncClient(headers=headers, timeout=30) as client:
                response = await client.get(url)
                response.raise_for_status()
                html = response.text

                # Extract JWPlayer configuration
                # Look for the playlist sources in the page
                sources = self._extract_sources_from_html(html)
                
                if not sources:
                    logger.warning("Could not find video sources in VOE page.")
                    return None

                # Select the best source based on quality preference
                selected_url = self._select_source(sources, quality)
                
                if selected_url:
                    logger.debug(f"Selected VOE source: {selected_url[:100]}...")
                    return selected_url
                
                return None

        except Exception as e:
            logger.error(f"Error extracting VOE URL: {e}", exc_info=True)
            return None

    def _extract_sources_from_html(self, html: str) -> list:
        """Extract video sources from JWPlayer configuration in HTML."""
        sources = []
        
        # Pattern 1: Look for source variable with m3u8 or mp4
        source_match = re.search(r"'source'\s*:\s*'([^']+)'", html)
        if source_match:
            url = source_match.group(1)
            if '.m3u8' in url:
                sources.append({'file': url, 'type': 'hls', 'label': 'HLS'})
            elif '.mp4' in url:
                sources.append({'file': url, 'type': 'mp4', 'label': 'MP4'})
        
        # Pattern 2: Look for file in playlist sources
        file_matches = re.findall(r'"file"\s*:\s*"([^"]+)"', html)
        for file_url in file_matches:
            if '.m3u8' in file_url:
                sources.append({'file': file_url, 'type': 'hls', 'label': 'HLS'})
            elif '.mp4' in file_url:
                # Try to extract label from context
                label_match = re.search(rf'"{re.escape(file_url)}"[^}}]*"label"\s*:\s*"([^"]+)"', html)
                label = label_match.group(1) if label_match else 'MP4'
                sources.append({'file': file_url, 'type': 'mp4', 'label': label})
        
        # Pattern 3: Look for fallback sources
        fallback_matches = re.findall(r'"fallback"\s*:\s*\[(.*?)\]', html, re.DOTALL)
        for fallback_block in fallback_matches:
            file_matches = re.findall(r'"file"\s*:\s*"([^"]+)"', fallback_block)
            label_matches = re.findall(r'"label"\s*:\s*"([^"]+)"', fallback_block)
            for i, file_url in enumerate(file_matches):
                label = label_matches[i] if i < len(label_matches) else 'MP4'
                sources.append({'file': file_url, 'type': 'mp4', 'label': label})
        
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
